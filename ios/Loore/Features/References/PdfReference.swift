import SwiftUI
import UniformTypeIdentifiers

// A PDF someone else wrote, saved as a reference: the second part of the
// "Save a reference" sheet (web `PdfReferenceUpload`, PR 885; Peter,
// 2026-12-11: "we want the phone apps to mirror the web apps"). The same two
// requests the web makes: `POST /api/import/analyze` reads the file, then
// `POST /api/import/confirm` with `whose_writing: "someone_else"` keeps it as
// one reference (the server's `_save_pdf_reference`), never as the person's
// entries. Between the two the person sees what was read, and saves or cancels.

/// The words of the PDF part; the web says the same.
enum PdfReferenceCopy {
    static let introLead = "Or save a PDF someone else wrote, such as a paper or a book. A PDF you wrote belongs on the "
    static let introLink = "Import page"
    static let choose = "Choose a PDF"
    static let reading = "Reading the PDF…"
    static let save = "Save as a reference"
    static let saving = "Saving…"
    static let cancel = "Cancel"
    static let notAPDF = "Choose a PDF file."
    static let noText = "Loore could not read a PDF from this file."
    static let truncatedSaved = "Saved. The PDF was longer than a reference holds, so only its beginning was saved."
    static let saveFailed = "Could not save the PDF. Please try again."
    /// The web's `FILE_READ_MESSAGE`: the picked file could not be copied.
    static let fileRead = "Loore couldn't read this file from your phone. If it's in Google Drive or another cloud app, open it there, download it, and pick it from Downloads."
    static let analyzeFailed = "Error analyzing import file. Please try again."

    /// A refusal that arrives after the sheet was closed (web `pdfNotSavedMessage`).
    static func notSaved(_ reason: String) -> String {
        if reason == saveFailed { return reason }
        let text = reason.jsTrimmed
        return "Could not save the PDF. " + (text.last.map { ".!?".contains($0) } == true ? text : text + ".")
    }

    /// "“Title” by Author, N pages, M chapters from its bookmarks." and, for a
    /// PDF longer than a reference holds, how much of it is saved.
    static func summary(_ pdf: PdfAnalysis) -> String {
        var line = "“\(pdf.title)”"
        if let author = pdf.author, !author.isEmpty { line += " by \(author)" }
        line += ", \(pdf.pages) page\(pdf.pages == 1 ? "" : "s")"
        if pdf.chapters > 0 { line += ", \(pdf.chapters) chapters from its bookmarks" }
        line += "."
        if pdf.truncated {
            line += " This PDF is longer than a reference holds: only the first \(jsLocaleNumber(pdf.charCap)) characters are saved."
        }
        return line
    }

    /// Why the PDF was not read (the web's `describeAnalyzeError` for a PDF):
    /// the server's sentence when it gave one.
    static func analyzeError(_ error: APIError) -> String {
        if let message = error.serverMessage, !message.isEmpty { return message }
        if case .transport(let code, _) = error {
            if code == NSURLErrorTimedOut {
                return "The upload took too long and was stopped. Large files on a slow connection can do this. Try again on Wi-Fi, or with a smaller PDF."
            }
            return "The file didn't reach Loore. Check your connection and try again. If the file is in Google Drive or another cloud app, download it to your phone first and pick it from Downloads."
        }
        switch error.status {
        case 413?: return "This file is too big to upload."
        case 504?: return "Reading this PDF took too long. Split it into smaller PDFs and upload them one by one."
        case 502?, 503?: return "Loore couldn't take the file just now. Please try again in a minute."
        case let status? where status >= 500:
            return "Something went wrong while reading this PDF. You can try again, or save it again as a PDF (Print, then Save as PDF) and upload that copy."
        default: return analyzeFailed
        }
    }
}

/// What `/import/analyze` read from a PDF: the entry posted back to the
/// confirm as it came, and what the summary line shows.
struct PdfAnalysis {
    /// The analyze answer's file entry (content, reference, …), sent back unchanged.
    let raw: [String: Any]
    let title: String
    let author: String?
    let pages: Int
    let chapters: Int
    let truncated: Bool
    let charCap: Int

    /// Nil unless the entry is a PDF's (`source_format: "pdf"`).
    init?(file: [String: Any]) {
        guard file["source_format"] as? String == "pdf" else { return nil }
        raw = file
        let reference = file["reference"] as? [String: Any] ?? [:]
        func int(_ value: Any?) -> Int { (value as? NSNumber)?.intValue ?? 0 }
        let refTitle = (reference["title"] as? String)?.jsTrimmed ?? ""
        title = refTitle.isEmpty ? (file["filename_without_ext"] as? String ?? "") : refTitle
        author = reference["author"] as? String
        pages = int(file["pages"])
        chapters = int(file["chapters"])
        truncated = (reference["truncated"] as? NSNumber)?.boolValue ?? false
        charCap = int(reference["char_cap"])
    }
}

/// The PDF part's state: reading, the analysis on show, saving, the line under it.
@MainActor
@Observable
final class PdfReferenceModel {
    enum Stage: Equatable { case reading, saving }

    private(set) var stage: Stage?
    private(set) var analyzed: PdfAnalysis?
    private(set) var error: String?
    /// Drives the system document picker (PDFs only).
    var choosing = false

    var busy: Bool { stage != nil }

    func choose() {
        guard !busy else { return }
        error = nil
        choosing = true
    }

    /// The document picker's answer.
    func picked(_ result: Result<URL, Error>, api: APIClient) async {
        guard case .success(let url) = result else { return }
        await analyze(url, api: api)
    }

    /// Reads the PDF: a copy is made inside the app first (a file from Files or
    /// iCloud is readable only while its security-scoped access is open), then
    /// uploaded with the Import page's multipart body, as the field `zip_file`.
    func analyze(_ url: URL, api: APIClient) async {
        guard !busy else { return }
        error = nil
        analyzed = nil
        guard url.pathExtension.lowercased() == "pdf" else {
            error = PdfReferenceCopy.notAPDF
            return
        }
        stage = .reading
        defer { stage = nil }
        let directory: URL
        do {
            directory = try ImportFiles.workDirectory()
        } catch {
            self.error = PdfReferenceCopy.fileRead
            return
        }
        defer { try? FileManager.default.removeItem(at: directory) }
        let body: (url: URL, contentType: String)
        do {
            body = try await Task.detached(priority: .userInitiated) { () throws -> (url: URL, contentType: String) in
                let copy = try ImportFiles.copyPicked(url, into: directory)
                if ImportFiles.fileSize(copy) > ImportFiles.uploadLimit { throw ImportFiles.Failure.tooLarge }
                return try ImportFiles.multipartBody(field: "zip_file", filename: copy.lastPathComponent,
                                                     mimeType: "application/pdf", source: copy, into: directory)
            }.value
        } catch ImportFiles.Failure.tooLarge {
            error = ImportFiles.message(.tooLarge, kind: .markdown)
            return
        } catch {
            self.error = PdfReferenceCopy.fileRead
            return
        }
        do {
            var request = APIRequest(.post, APIPath.importMarkdownAnalyze)
            request.contentType = body.contentType
            request.timeout = 300
            let (data, _) = try await api.upload(request, fromFile: body.url)
            let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
            let files = object["files"] as? [[String: Any]] ?? []
            if let pdf = files.lazy.compactMap(PdfAnalysis.init(file:)).first {
                analyzed = pdf
            } else {
                error = PdfReferenceCopy.noText
            }
        } catch let failure as APIError {
            error = PdfReferenceCopy.analyzeError(failure)
        } catch {
            self.error = PdfReferenceCopy.analyzeFailed
        }
    }

    /// The confirm's body, as the web sends it.
    static func confirmBody(_ pdf: PdfAnalysis) -> [String: Any] {
        ["files": [pdf.raw], "import_type": "separate_nodes", "date_ordering": "modified",
         "privacy_level": "private", "whose_writing": "someone_else"]
    }

    /// "Save as a reference". The refusal also stays under the part (shown
    /// when the sheet is open, or opened again).
    func save(api: APIClient) async -> SaveLinkOutcome? {
        guard let pdf = analyzed, !busy else { return nil }
        stage = .saving
        error = nil
        defer { stage = nil }
        do {
            // The text can be long: sent from a file, as the Import page's confirm.
            let json = try JSONSerialization.data(withJSONObject: Self.confirmBody(pdf))
            var request = APIRequest(.post, APIPath.importMarkdownConfirm)
            request.contentType = "application/json"
            request.timeout = 90
            let directory = try ImportFiles.workDirectory()
            defer { try? FileManager.default.removeItem(at: directory) }
            let file = directory.appendingPathComponent("confirm.json")
            try json.write(to: file)
            let (data, _) = try await api.upload(request, fromFile: file)
            let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
            analyzed = nil
            let id = (object["reference_id"] as? NSNumber)?.intValue
            let created = ((object["created"] as? NSNumber)?.intValue ?? 0) > 0
            let truncated = (object["truncated"] as? NSNumber)?.boolValue ?? false
            return created ? .pdfSaved(id: id, truncated: truncated) : .pdfAlreadySaved(id: id)
        } catch {
            let reason = (error as? APIError)?.body?.error.flatMap { $0.isEmpty ? nil : $0 }
                ?? PdfReferenceCopy.saveFailed
            self.error = reason
            return .pdfRefused(reason)
        }
    }

    func cancel() {
        guard !busy else { return }
        analyzed = nil
        error = nil
    }
}

/// Under the link field, after a hairline: the sentence, then "Choose a PDF",
/// or what was read with "Save as a reference" and Cancel; the line under it.
struct PdfReferencePart: View {
    @Bindable var model: PdfReferenceModel
    let onSave: () -> Void
    let onOpenImport: () -> Void
    @Environment(AppState.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Rectangle().fill(LooreColor.border).frame(height: 1).accessibilityHidden(true)
                .padding(.bottom, 8)
            intro
            if let pdf = model.analyzed {
                Text(PdfReferenceCopy.summary(pdf))
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("pdfReference.summary")
                HStack(spacing: 8) {
                    Button(model.stage == .saving ? PdfReferenceCopy.saving : PdfReferenceCopy.save, action: onSave)
                        .buttonStyle(.looreFilled)
                        .disabled(model.busy)
                        .accessibilityIdentifier("pdfReference.save")
                    Button(PdfReferenceCopy.cancel) { model.cancel() }
                        .buttonStyle(.looreOutline)
                        .disabled(model.busy)
                        .accessibilityIdentifier("pdfReference.cancel")
                }
            } else {
                Button(model.stage == .reading ? PdfReferenceCopy.reading : PdfReferenceCopy.choose) { model.choose() }
                    .buttonStyle(.looreOutline)
                    .disabled(model.busy)
                    .opacity(model.busy ? 0.6 : 1)
                    .accessibilityIdentifier("pdfReference.choose")
            }
            if let error = model.error {
                Text(error)
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.accent)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("pdfReference.error")
            }
        }
        .fileImporter(isPresented: $model.choosing, allowedContentTypes: [.pdf]) { result in
            Task { await model.picked(result, api: app.api) }
        }
    }

    /// The web's sentence; "Import page" opens it.
    private var intro: some View {
        (Text(PdfReferenceCopy.introLead)
         + Text("[\(PdfReferenceCopy.introLink)](loore-app://import)").foregroundColor(LooreColor.accent)
         + Text("."))
            .font(LooreFont.sans(14.4, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .lineSpacing(4)
            .fixedSize(horizontal: false, vertical: true)
            .environment(\.openURL, OpenURLAction { _ in
                onOpenImport()
                return .handled
            })
            .accessibilityIdentifier("pdfReference.intro")
    }
}
