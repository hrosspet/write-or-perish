import Foundation
import ZIPFoundation

/// File work for imports (design doc §10): the archive is read with
/// ZIPFoundation from disk (central directory + one entry streamed to a
/// temporary file), never loaded into memory whole; multipart bodies are
/// written to a temporary file and uploaded from it.
enum ImportFiles {
    enum Failure: Error, Equatable {
        /// The web's zip messages, verbatim.
        case unreadableZip
        case noConversations
        case tooLarge
    }

    /// nginx `client_max_body_size 200M` on `/api/`.
    static let uploadLimit: Int64 = 200 * 1024 * 1024
    static let chunkSize = 1 << 20

    static func message(_ failure: Failure, kind: ImportKind) -> String {
        switch failure {
        case .unreadableZip: return "Could not read the zip file. Please make sure it's a valid data export."
        case .noConversations:
            return "Could not find conversations.json in the zip archive. Please upload the original data export."
        case .tooLarge:
            return kind == .chatgpt ? "conversations.json is too large to upload. Please contact support."
                : "This file is larger than 200 MB, the most Loore accepts in one upload."
        }
    }

    // MARK: Markdown, Word (.docx) or PDF (web `utils/docxUpload.js`)

    /// The backend's `MSG_OLD_DOC`, said before any upload (web `localFileError`).
    static let oldDocMessage =
        "Old Word (.doc) files can't be imported. Open it in Word or Google Docs, save it as .docx, and upload that."
    /// The picked file could not be copied into the app (web `FILE_READ_MESSAGE`).
    static let fileReadMessage =
        "Loore couldn't read this file from your phone. If it's in Google Drive or another cloud app, open it there, download it, and pick it from Downloads."

    static func mimeType(forExtension ext: String) -> String {
        switch ext.lowercased() {
        case "pdf": return "application/pdf"
        case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "md": return "text/markdown"
        case "txt": return "text/plain"
        default: return "application/zip"
        }
    }

    /// One Markdown or text file on its own: one document, as a zip holding
    /// only it (web `isSingleTextFile`).
    static func isSingleTextFile(extension ext: String) -> Bool {
        ["md", "txt"].contains(ext.lowercased())
    }

    /// One document that is not an archive (Markdown, text, Word or PDF): it is
    /// imported at once, with no confirm dialog (web `isSingleDocument`; Peter,
    /// 2026-12-15: the dialog is for archives and folders of several files).
    static func isSingleDocument(extension ext: String) -> Bool {
        ["md", "txt", "docx", "pdf"].contains(ext.lowercased())
    }

    /// The `last_modified` field sent with one Markdown or text file: its
    /// modification time in milliseconds since 1970 UTC, as the web sends
    /// `File.lastModified` (the server dates the entry by it, as a zip entry's
    /// time dates a file in a zip). Nil without one.
    static func lastModifiedField(of url: URL) -> String? {
        guard let date = try? url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
        else { return nil }
        return String(Int64((date.timeIntervalSince1970 * 1000).rounded()))
    }

    /// The web's `describeAnalyzeError` for the Markdown / Word / PDF importer:
    /// the server's sentence when it gave one, else words for what went wrong.
    static func documentAnalyzeMessage(_ error: APIError, pdf: Bool) -> String {
        if let message = error.serverMessage, !message.isEmpty { return message }
        if case .transport(let code, _) = error {
            if code == NSURLErrorTimedOut {
                return pdf
                    ? "The upload took too long and was stopped. Large files on a slow connection can do this. Try again on Wi-Fi, or with a smaller PDF."
                    : "The upload took too long and was stopped. Large files on a slow connection can do this. Try again on Wi-Fi, or with a copy of the document without pictures."
            }
            return "The file didn't reach Loore. Check your connection and try again. If the file is in Google Drive or another cloud app, download it to your phone first and pick it from Downloads."
        }
        switch error.status {
        case 413?: return "This file is too big to upload."
        case 504?:
            return pdf ? "Reading this PDF took too long. Split it into smaller PDFs and upload them one by one."
                : "Converting this document took too long. Try splitting it into smaller documents."
        case 502?, 503?: return "Loore couldn't take the file just now. Please try again in a minute."
        case let status? where status >= 500:
            return pdf
                ? "Something went wrong while reading this PDF. You can try again, or save it again as a PDF (Print, then Save as PDF) and upload that copy."
                : "Something went wrong while reading this file. You can try again, or save the document again as .docx and upload that copy."
        default: return "Error analyzing import file. Please try again."
        }
    }

    /// A .docx rebuilt without its `word/media/` entries (pictures), which the
    /// server never reads (web `stripDocxMedia`); every other entry is copied
    /// unchanged. Nil when there are none or the file can't be read as a zip:
    /// the original goes then, and the server says what is wrong with it.
    static func docxWithoutMedia(_ source: URL, into directory: URL) -> URL? {
        guard let archive = try? Archive(url: source, accessMode: .read) else { return nil }
        let isMedia: (Entry) -> Bool = { $0.path.hasPrefix("word/media/") }
        guard archive.contains(where: isMedia) else { return nil }
        let target = directory.appendingPathComponent("without-media-\(UUID().uuidString).docx")
        do {
            let out = try Archive(url: target, accessMode: .create)
            for entry in archive where !isMedia(entry) {
                if entry.type == .directory {
                    try out.addEntry(with: entry.path, type: .directory, uncompressedSize: Int64(0),
                                     provider: { _, _ in Data() })
                    continue
                }
                var data = Data()
                _ = try archive.extract(entry, bufferSize: chunkSize) { data.append($0) }
                let bytes = data
                try out.addEntry(with: entry.path, type: .file, uncompressedSize: Int64(bytes.count),
                                 compressionMethod: .deflate,
                                 provider: { position, size in
                                     bytes.subdata(in: Int(position)..<Int(position) + size)
                                 })
            }
            return target
        } catch {
            try? FileManager.default.removeItem(at: target)
            return nil
        }
    }

    /// A private temporary directory for one import's files.
    static func workDirectory() throws -> URL {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("import-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static func fileSize(_ url: URL) -> Int64 {
        ((try? FileManager.default.attributesOfItem(atPath: url.path)[.size]) as? NSNumber)?.int64Value ?? 0
    }

    /// The web's `extractConversationFiles`: every entry whose basename is
    /// `conversations.json` or a numbered shard `conversations-<digits>.json`
    /// (ChatGPT splits its export this way), sorted by name, each streamed to
    /// `directory/<basename>`. Names such as `sectioned_conversations.json`
    /// do not match. With `includeExtras` (ChatGPT only),
    /// `sectioned_conversations.json` and `group_chats.json` follow as their
    /// own files; the server tells parts apart by name. Otherwise the largest `.json` whose top level is an
    /// array, streamed to `directory/conversations.json`.
    static func extractConversations(from zipURL: URL, into directory: URL,
                                     includeExtras: Bool = false) throws -> [URL] {
        let archive: Archive
        do {
            archive = try Archive(url: zipURL, accessMode: .read)
        } catch {
            throw Failure.unreadableZip
        }
        let files = archive.filter { $0.type == .file }
        if files.isEmpty && fileSize(zipURL) > 0 && !looksLikeZip(zipURL) { throw Failure.unreadableZip }
        let target = directory.appendingPathComponent("conversations.json")
        let named = files
            .map { (entry: $0, name: ($0.path as NSString).lastPathComponent) }
            .filter { $0.name.range(of: #"^conversations(-\d+)?\.json$"#, options: .regularExpression) != nil }
            .sorted { $0.name < $1.name }
        if !named.isEmpty {
            var urls: [URL] = []
            let extras = !includeExtras ? [] : files
                .map { (entry: $0, name: ($0.path as NSString).lastPathComponent) }
                .filter { $0.name.range(of: #"^(sectioned_conversations|group_chats)\.json$"#, options: .regularExpression) != nil }
                .sorted { $0.name < $1.name }
            for item in named + extras {
                let url = directory.appendingPathComponent(item.name)
                try extract(item.entry, from: archive, to: url)
                urls.append(url)
            }
            return urls
        }
        let candidates = files.filter { $0.path.lowercased().hasSuffix(".json") }
            .sorted { $0.uncompressedSize > $1.uncompressedSize }
        for entry in candidates {
            let candidate = directory.appendingPathComponent("candidate.json")
            try? FileManager.default.removeItem(at: candidate)
            guard (try? extract(entry, from: archive, to: candidate)) != nil else { continue }
            if topLevelIsArray(candidate) {
                try? FileManager.default.removeItem(at: target)
                try FileManager.default.moveItem(at: candidate, to: target)
                return [target]
            }
        }
        throw Failure.noConversations
    }

    private static func extract(_ entry: Entry, from archive: Archive, to url: URL) throws {
        try? FileManager.default.removeItem(at: url)
        _ = try archive.extract(entry, to: url, bufferSize: chunkSize)
    }

    private static func looksLikeZip(_ url: URL) -> Bool {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return false }
        defer { try? handle.close() }
        let magic = (try? handle.read(upToCount: 4)) ?? Data()
        return magic.starts(with: [0x50, 0x4B])
    }

    /// The web parses the candidate and checks `Array.isArray`. Natively the
    /// file is not parsed whole: its first non-blank byte must be `[` and the
    /// last `]` (a valid export is one JSON array).
    static func topLevelIsArray(_ url: URL) -> Bool {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return false }
        defer { try? handle.close() }
        let head = (try? handle.read(upToCount: 4096)) ?? Data()
        guard let first = head.first(where: { !isBlank($0) }), first == UInt8(ascii: "[") else { return false }
        let size = (try? handle.seekToEnd()) ?? 0
        let tailStart = size > 4096 ? size - 4096 : 0
        try? handle.seek(toOffset: tailStart)
        let tail = (try? handle.readToEnd()) ?? Data()
        return tail.last(where: { !isBlank($0) }) == UInt8(ascii: "]")
    }

    private static func isBlank(_ byte: UInt8) -> Bool {
        byte == 0x20 || byte == 0x0A || byte == 0x0D || byte == 0x09
    }

    /// Writes `multipart/form-data` with one file part (copied in 1 MB chunks)
    /// to `directory/body.multipart`; returns the body file and its content type.
    static func multipartBody(field: String, filename: String, mimeType: String, source: URL,
                              into directory: URL) throws -> (url: URL, contentType: String) {
        try multipartBody(field: field, mimeType: mimeType, parts: [(filename, source)], into: directory)
    }

    /// Like the single-file variant, with one file part per `(filename, source)`
    /// under the same field, in the given order (the server concatenates
    /// them).
    /// `fields`: plain form fields after the files (name, value), in order.
    static func multipartBody(field: String, mimeType: String, parts: [(filename: String, source: URL)],
                              fields: [(name: String, value: String)] = [],
                              into directory: URL) throws -> (url: URL, contentType: String) {
        let boundary = "LooreBoundary-\(UUID().uuidString)"
        let bodyURL = directory.appendingPathComponent("body.multipart")
        FileManager.default.createFile(atPath: bodyURL.path, contents: nil)
        let out = try FileHandle(forWritingTo: bodyURL)
        defer { try? out.close() }
        for (index, part) in parts.enumerated() {
            let safeName = part.filename.replacingOccurrences(of: "\"", with: "")
            let lead = index == 0 ? "" : "\r\n"
            try out.write(contentsOf: Data("\(lead)--\(boundary)\r\nContent-Disposition: form-data; name=\"\(field)\"; filename=\"\(safeName)\"\r\nContent-Type: \(mimeType)\r\n\r\n".utf8))
            let input = try FileHandle(forReadingFrom: part.source)
            defer { try? input.close() }
            while let chunk = try input.read(upToCount: chunkSize), !chunk.isEmpty {
                try out.write(contentsOf: chunk)
            }
        }
        for item in fields {
            let name = item.name.replacingOccurrences(of: "\"", with: "")
            try out.write(contentsOf: Data("\r\n--\(boundary)\r\nContent-Disposition: form-data; name=\"\(name)\"\r\n\r\n\(item.value)".utf8))
        }
        try out.write(contentsOf: Data("\r\n--\(boundary)--\r\n".utf8))
        return (bodyURL, "multipart/form-data; boundary=\(boundary)")
    }

    /// Copies a picked (security-scoped) file into `directory`.
    static func copyPicked(_ url: URL, into directory: URL) throws -> URL {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let target = directory.appendingPathComponent(url.lastPathComponent.isEmpty ? "import.zip" : url.lastPathComponent)
        try? FileManager.default.removeItem(at: target)
        try FileManager.default.copyItem(at: url, to: target)
        return target
    }
}
