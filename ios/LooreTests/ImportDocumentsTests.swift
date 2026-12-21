import XCTest
import SwiftUI
import ZIPFoundation
import UniformTypeIdentifiers
@testable import Loore

// The Import page's fourth way, "Import Markdown, Word (.docx) or PDF", as
// the web has it (Peter, 2026-12-11: "we want the phone apps to mirror the web
// apps"): one file (.zip, .md, .txt, .docx or .pdf) to /import/analyze, then
// /import/confirm with whose_writing "mine" for a PDF, against a stub that
// refuses what the real routes refuse. One document that is not an archive gets
// the short dialog: the number of tokens, privacy and AI usage (Peter,
// 2026-12-15); a zip keeps the full dialog.

private let pdfAnalyze = """
{"files":[{"name":"essay.pdf","filename_without_ext":"essay","content":"My essay.","size":9,"modified_at":"2026-12-01T10:00:00",
 "token_count":3,"source_format":"pdf","pages":7,"chapters":2,
 "reference":{"title":"essay","author":null,"truncated":false,"char_cap":99000}}],
 "total_files":1,"total_tokens":3,"total_size":9,"errors":[]}
"""
private let docxAnalyze = """
{"files":[{"name":"letter.docx","filename_without_ext":"letter","content":"Dear river","size":10,"modified_at":"2026-12-01T10:00:00",
 "token_count":3,"source_format":"docx"}],"total_files":1,"total_tokens":3,"total_size":10,"errors":[]}
"""

@MainActor
final class ImportDocumentsTests: StubbedAppTestCase {
    private var dir: URL!

    override func setUp() async throws {
        try await super.setUp()
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("import-docs-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: dir)
        try await super.tearDown()
    }

    private func file(_ name: String, _ text: String = "%PDF-1.7\nbody") throws -> URL {
        let url = dir.appendingPathComponent(name)
        try Data(text.utf8).write(to: url)
        return url
    }

    private func zip(_ name: String, _ entries: [String: Data]) throws -> URL {
        let url = dir.appendingPathComponent(name)
        let archive = try Archive(url: url, accessMode: .create)
        for (path, data) in entries.sorted(by: { $0.key < $1.key }) {
            try archive.addEntry(with: path, type: .file, uncompressedSize: Int64(data.count),
                                 compressionMethod: .deflate) { position, size in
                data.subdata(in: Int(position)..<Int(position) + size)
            }
        }
        return url
    }

    /// The routes as the server has them: analyze wants a `zip_file` part and
    /// takes .zip, .docx and .pdf (a .doc gets MSG_OLD_DOC); confirm wants
    /// `whose_writing` for a PDF (backend import_data.py).
    private func installRoutes(analyze: StubResponse? = nil,
                               confirm: StubResponse = .json(201, #"{"created":1,"skipped":0,"restored":0,"updated":0}"#)) {
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/import/analyze":
                let text = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
                guard text.contains(#"name="zip_file""#) else { return .json(400, #"{"error":"No zip_file provided"}"#) }
                if text.contains(#".doc""#) {
                    return .json(400, #"{"error":"Old Word (.doc) files can't be imported. Open it in Word or Google Docs, save it as .docx, and upload that."}"#)
                }
                if let analyze { return analyze }
                return .json(200, text.contains(#"filename="essay.pdf""#) ? pdfAnalyze : docxAnalyze)
            case "/api/import/confirm":
                let body = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
                let files = body["files"] as? [[String: Any]] ?? []
                if files.contains(where: { $0["source_format"] as? String == "pdf" }),
                   !["mine", "someone_else"].contains(body["whose_writing"] as? String ?? "") {
                    return .json(400, #"{"error":"Choose whose writing this is: yours, or someone else's."}"#)
                }
                return confirm
            default:
                return .json(404, "{}")
            }
        }
    }

    func testTheButtonAndWhatThePickerOffers() {
        XCTAssertEqual(ImportKind.markdown.buttonTitle, "Import Markdown, Word (.docx) or PDF")
        let types = ImportKind.markdown.pickerTypes.map(\.identifier)
        XCTAssertTrue(types.contains(UTType.zip.identifier))
        XCTAssertTrue(types.contains(UTType.pdf.identifier))
        XCTAssertTrue(types.contains("org.openxmlformats.wordprocessingml.document"))
        XCTAssertTrue(types.contains("com.microsoft.word.doc"), "picked to be told it can't be imported, as the web")
        XCTAssertTrue(types.contains(UTType.plainText.identifier), "one .txt (and Markdown, which is plain text)")
        XCTAssertEqual(ImportKind.claude.pickerTypes, [.zip])
        XCTAssertEqual(ImportKind.twitter.pickerTypes, [.zip])
    }

    func testAPDFOpensTheShortDialogAndGoesInAsTheirOwnWriting() async throws {
        installRoutes(confirm: .json(201, #"{"created":1,"skipped":0,"restored":0,"updated":0,"entry_id":41}"#))
        let model = ImportModel(app: app)
        await model.picked(try file("essay.pdf"), kind: .markdown)
        XCTAssertNil(model.error)
        let request = try XCTUnwrap(StubURLProtocol.requests.first)
        let sent = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
        XCTAssertTrue(sent.contains(#"name="zip_file"; filename="essay.pdf""#))
        XCTAssertTrue(sent.contains("Content-Type: application/pdf"))
        XCTAssertTrue(sent.contains("%PDF-1.7"))

        // The short dialog waits for Confirm Import, at the account's AI usage.
        XCTAssertEqual(calls, ["POST /api/import/analyze"])
        XCTAssertNotNil(model.analysis)
        XCTAssertTrue(model.singleDocument)
        XCTAssertEqual(model.aiUsage, .chat, "the account's default AI usage, as the web")

        await model.confirm()
        let body = try XCTUnwrap(body(of: "POST /api/import/confirm"))
        XCTAssertEqual(body["whose_writing"] as? String, "mine")
        XCTAssertEqual(body["privacy_level"] as? String, "private")
        XCTAssertEqual(body["ai_usage"] as? String, "chat")
        XCTAssertNil(body["import_type"], "one document is one entry")
        XCTAssertNil(body["date_ordering"])
        XCTAssertEqual((body["files"] as? [[String: Any]])?.first?["content"] as? String, "My essay.")
        XCTAssertEqual(model.result?.created, 1, "Import Finished")
        XCTAssertEqual(model.result?.entryId, 41)
        XCTAssertNil(model.analysis)
        XCTAssertFalse(model.singleDocument)
        XCTAssertNil(model.error)
    }

    /// A re-import of a document already in Loore applies the AI usage picked in
    /// the dialog, not the account's.
    func testTheAIUsagePickedIsSent() async throws {
        installRoutes(analyze: .json(200, docxAnalyze),
                      confirm: .json(201, #"{"created":0,"skipped":0,"restored":0,"updated":1,"entry_id":3}"#))
        let model = ImportModel(app: app)
        await model.picked(try file("letter.docx", "not a zip"), kind: .markdown)
        model.aiUsage = .train
        await model.confirm()
        XCTAssertEqual(body(of: "POST /api/import/confirm")?["ai_usage"] as? String, "train")
        XCTAssertEqual(model.result?.updated, 1)
    }

    func testAZipKeepsTheDialogAndItsChoices() async throws {
        installRoutes(analyze: .json(200, docxAnalyze))
        let model = ImportModel(app: app)
        await model.picked(try zip("notes.zip", ["a.md": Data("# a".utf8)]), kind: .markdown)
        XCTAssertEqual(calls, ["POST /api/import/analyze"], "the dialog waits for Confirm Import")
        XCTAssertNotNil(model.analysis)
        XCTAssertFalse(model.singleDocument)
        let body = model.confirmBody(try XCTUnwrap(model.analysis), onDeleted: nil)
        XCTAssertEqual(body["ai_usage"] as? String, "chat")
        XCTAssertEqual(body["import_type"] as? String, "separate_nodes")
        XCTAssertEqual(body["date_ordering"] as? String, "modified")
    }

    func testASingleDocumentMatchingADeletedEntryAsksThenImports() async throws {
        var confirms = 0
        StubURLProtocol.install { request in
            if request.url?.path == "/api/import/analyze" { return .json(200, docxAnalyze) }
            confirms += 1
            return confirms == 1
                ? .json(409, #"{"error":"deleted_content_matches","deleted_matches":1}"#)
                : .json(201, #"{"created":0,"skipped":0,"restored":1,"updated":0,"entry_id":9}"#)
        }
        let model = ImportModel(app: app)
        await model.picked(try file("walk-notes.md", "# Walk"), kind: .markdown)
        await model.confirm()
        XCTAssertEqual(model.deletedMatches, 1, "the question still comes up")
        XCTAssertNotNil(model.analysis, "the short dialog stays behind it")
        await model.resolveDeleted("restore")
        let body = try XCTUnwrap(body(of: "POST /api/import/confirm"))
        XCTAssertEqual(body["on_deleted"] as? String, "restore")
        XCTAssertEqual(body["ai_usage"] as? String, "chat")
        XCTAssertNil(body["import_type"])
        XCTAssertEqual(model.result?.restored, 1)
        XCTAssertEqual(model.result?.entryId, 9)
    }

    func testCancellingTheDeletedQuestionReturnsToTheShortDialog() async throws {
        StubURLProtocol.install { request in
            request.url?.path == "/api/import/analyze"
                ? .json(200, docxAnalyze)
                : .json(409, #"{"error":"deleted_content_matches","deleted_matches":1}"#)
        }
        let model = ImportModel(app: app)
        await model.picked(try file("walk-notes.md", "# Walk"), kind: .markdown)
        await model.confirm()
        await model.resolveDeleted(nil)
        XCTAssertNotNil(model.analysis)
        XCTAssertTrue(model.singleDocument)
        XCTAssertNil(model.result)
        model.cancel()
        XCTAssertNil(model.analysis)
        XCTAssertFalse(model.singleDocument)
    }

    func testAFailedSingleDocumentImportSaysWhyInItsDialog() async throws {
        installRoutes(confirm: .json(409, #"{"error":"Another import is still running. Wait until it finishes, then try again.","code":"import_running"}"#))
        let model = ImportModel(app: app)
        await model.picked(try file("walk-notes.md", "# Walk"), kind: .markdown)
        await model.confirm()
        XCTAssertEqual(model.error, "Another import is still running. Wait until it finishes, then try again.")
        XCTAssertNotNil(model.analysis, "the dialog stays open with the message")
        XCTAssertFalse(model.busy)
    }

    func testOpenTheEntryClosesTheResultAndTheSheetFirst() async throws {
        installRoutes(confirm: .json(201, #"{"created":1,"skipped":0,"restored":0,"updated":0,"entry_id":41}"#))
        let model = ImportModel(app: app)
        await model.picked(try file("walk-notes.md", "# Walk"), kind: .markdown)
        await model.confirm()
        var steps: [String] = []
        await model.openEntry(41, close: { steps.append("sheet closed") }, open: { steps.append("opened \($0)") })
        XCTAssertNil(model.result)
        XCTAssertEqual(steps, ["sheet closed", "opened 41"])
    }

    /// The Beta walk of 2026-12-12: one Markdown file goes up on its own, with
    /// its modification time (web `last_modified`), as a zip holding only it.
    func testOneMarkdownFileGoesUpWithItsOwnTime() async throws {
        installRoutes(analyze: .json(200, docxAnalyze))
        let md = try file("walk-notes.md", "# Walk notes\n\nThe river was high.")
        let time = Date(timeIntervalSince1970: 1_765_450_800)
        try FileManager.default.setAttributes([.modificationDate: time], ofItemAtPath: md.path)
        let model = ImportModel(app: app)
        await model.picked(md, kind: .markdown)
        XCTAssertNil(model.error)
        let request = try XCTUnwrap(StubURLProtocol.requests.first)
        let sent = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
        XCTAssertTrue(sent.contains(#"name="zip_file"; filename="walk-notes.md""#))
        XCTAssertTrue(sent.contains("Content-Type: text/markdown"))
        XCTAssertTrue(sent.contains("The river was high."))
        XCTAssertTrue(sent.contains("Content-Disposition: form-data; name=\"last_modified\"\r\n\r\n1765450800000\r\n"))
        XCTAssertTrue(model.singleDocument, "the short dialog")
        await model.confirm()
        let body = try XCTUnwrap(body(of: "POST /api/import/confirm"))
        XCTAssertNil(body["whose_writing"])
        XCTAssertEqual(body["ai_usage"] as? String, "chat")
        XCTAssertNil(body["import_type"])
    }

    func testATextFileIsPlainTextAndAPDFSendsNoTime() throws {
        XCTAssertEqual(ImportFiles.mimeType(forExtension: "TXT"), "text/plain")
        XCTAssertTrue(ImportFiles.isSingleTextFile(extension: "txt"))
        XCTAssertTrue(ImportFiles.isSingleTextFile(extension: "MD"))
        XCTAssertFalse(ImportFiles.isSingleTextFile(extension: "pdf"))
        XCTAssertFalse(ImportFiles.isSingleTextFile(extension: "zip"))
    }

    func testAZipOfMarkdownSendsNoWhoseWriting() throws {
        let model = ImportModel(app: app)
        let analysis = ImportAnalysis(kind: .markdown, raw: ["files": [["name": "a.md", "content": "x"]]])
        XCTAssertNil(analysis.pdfFile)
        XCTAssertNil(model.confirmBody(analysis, onDeleted: nil)["whose_writing"])
    }

    func testAWordDocumentGoesWithoutItsPictures() async throws {
        installRoutes()
        let docx = try zip("letter.docx", [
            "[Content_Types].xml": Data("<Types/>".utf8),
            "word/document.xml": Data("<w:document>Dear river</w:document>".utf8),
            "word/media/image1.png": Data(repeating: 0xAB, count: 50_000),
        ])
        let model = ImportModel(app: app)
        await model.picked(docx, kind: .markdown)
        XCTAssertNil(model.error)
        let request = try XCTUnwrap(StubURLProtocol.requests.first)
        let sent = request.httpBody ?? Data()
        let text = String(decoding: sent, as: UTF8.self)
        XCTAssertTrue(text.contains(#"filename="letter.docx""#), "its own name")
        XCTAssertTrue(text.contains("Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document"))
        XCTAssertTrue(text.contains("word/document.xml"))
        XCTAssertFalse(text.contains("word/media/image1.png"), "the picture is left out")
        XCTAssertNotNil(model.analysis, "the short dialog")
        XCTAssertTrue(model.singleDocument)
        XCTAssertNil(model.confirmBody(try XCTUnwrap(model.analysis), onDeleted: nil)["whose_writing"])
    }

    func testADocxWithoutPicturesOrNotAZipGoesAsItIs() throws {
        let plain = try zip("plain.docx", ["word/document.xml": Data("<w:document/>".utf8)])
        XCTAssertNil(ImportFiles.docxWithoutMedia(plain, into: dir))
        XCTAssertNil(ImportFiles.docxWithoutMedia(try file("broken.docx", "not a zip"), into: dir))
    }

    func testAnOldDocIsRefusedBeforeUploading() async throws {
        installRoutes()
        let model = ImportModel(app: app)
        await model.picked(try file("old.doc", "binary"), kind: .markdown)
        XCTAssertEqual(model.error,
                       "Old Word (.doc) files can't be imported. Open it in Word or Google Docs, save it as .docx, and upload that.")
        XCTAssertTrue(calls.isEmpty)
    }

    func testTheServersSentenceForAFileItCannotRead() async throws {
        installRoutes(analyze: .json(400, #"{"error":"This PDF is protected with a password. Save a copy without one and upload that."}"#))
        let model = ImportModel(app: app)
        await model.picked(try file("essay.pdf"), kind: .markdown)
        XCTAssertEqual(model.error, "This PDF is protected with a password. Save a copy without one and upload that.")
        XCTAssertNil(model.analysis)
    }

    func testTheWebsWordsWhenTheUploadFails() {
        func html(_ status: Int) -> APIError {
            APIError.from(status: status, contentType: "text/html", data: Data("<html></html>".utf8))
        }
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(html(413), pdf: true), "This file is too big to upload.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(html(504), pdf: true),
                       "Reading this PDF took too long. Split it into smaller PDFs and upload them one by one.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(html(504), pdf: false),
                       "Converting this document took too long. Try splitting it into smaller documents.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(html(502), pdf: false),
                       "Loore couldn't take the file just now. Please try again in a minute.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(html(500), pdf: false),
                       "Something went wrong while reading this file. You can try again, or save the document again as .docx and upload that copy.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(html(500), pdf: true),
                       "Something went wrong while reading this PDF. You can try again, or save it again as a PDF (Print, then Save as PDF) and upload that copy.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(.transport(code: NSURLErrorTimedOut, description: "t"), pdf: false),
                       "The upload took too long and was stopped. Large files on a slow connection can do this. Try again on Wi-Fi, or with a copy of the document without pictures.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(.transport(code: NSURLErrorNotConnectedToInternet, description: "o"), pdf: true),
                       "The file didn't reach Loore. Check your connection and try again. If the file is in Google Drive or another cloud app, download it to your phone first and pick it from Downloads.")
        XCTAssertEqual(ImportFiles.documentAnalyzeMessage(html(418), pdf: true), "Error analyzing import file. Please try again.")
    }

    func testFilesLeftOutAreListedOneLinePerMessage() {
        let analysis = ImportAnalysis(kind: .markdown, raw: ["errors": [
            ["name": "a.pdf", "error": "PDFs inside a zip can't be imported."],
            ["name": "b.doc", "error": "Old Word (.doc) files can't be imported."],
            ["name": "c.pdf", "error": "PDFs inside a zip can't be imported."],
        ]])
        XCTAssertEqual(analysis.errorLines, [
            "a.pdf, c.pdf: PDFs inside a zip can't be imported.",
            "b.doc: Old Word (.doc) files can't be imported.",
        ])
    }

    /// Review of #889: from Welcome's Import sheet, "References" in the
    /// documents sentence closes the sheet first, then References opens;
    /// nothing is imported.
    func testTheReferencesLinkClosesTheSheetBeforeOpeningReferences() async throws {
        let model = ImportModel(app: app)
        model.analysis = ImportAnalysis(kind: .markdown,
                                        raw: try JSONSerialization.jsonObject(with: Data(pdfAnalyze.utf8)) as? [String: Any] ?? [:])
        var steps: [String] = []
        model.leaveForReferences(close: { steps.append("sheet closed") }, open: { steps.append("References opened") })
        XCTAssertNil(model.analysis, "nothing is imported")
        XCTAssertEqual(steps, ["sheet closed"], "the sheet goes first")
        try await Task.sleep(nanoseconds: 600_000_000)
        XCTAssertEqual(steps, ["sheet closed", "References opened"])
        XCTAssertTrue(calls.isEmpty)
    }

    func testTheDocumentsSentenceIsTheWebs() {
        XCTAssertEqual(ImportModel.documentsOwnWritingLead + "References" + ImportModel.documentsOwnWritingTail,
                       "Loore imports documents as your own writing. If someone else wrote it, save it on References instead.")
    }

    func testWhichFilesGetTheShortDialog() {
        for ext in ["md", "TXT", "docx", "pdf"] { XCTAssertTrue(ImportFiles.isSingleDocument(extension: ext), ext) }
        for ext in ["zip", "doc", "json"] { XCTAssertFalse(ImportFiles.isSingleDocument(extension: ext), ext) }
    }
}

/// The Import page, Welcome's importer with the documents line, and a refused
/// .doc, light and dark, into `TEST_RUNNER_LOORE_SNAPSHOT_DIR` (skipped without it).
@MainActor
final class ImportDocumentsRenderingTests: StubbedAppTestCase {
    private func draw(_ name: String, _ view: AnyView, dir: URL) throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        for scheme in [ColorScheme.light, .dark] {
            let window = UIWindow(windowScene: scene)
            window.frame = scene.screen.bounds
            window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
            let root = UIHostingController(rootView: view.environment(app))
            window.rootViewController = root
            window.makeKeyAndVisible()
            RunLoop.main.run(until: Date().addingTimeInterval(1.5))
            let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            root.presentedViewController?.dismiss(animated: false)
            RunLoop.main.run(until: Date().addingTimeInterval(0.3))
            window.isHidden = true
            try image.pngData()?.write(to: dir.appendingPathComponent("\(name)-\(scheme == .dark ? "dark" : "light").png"))
        }
    }

    func testTheImportPageAndWelcomesImporter() throws {
        guard let path = ProcessInfo.processInfo.environment["LOORE_SNAPSHOT_DIR"], !path.isEmpty else {
            throw XCTSkip("set TEST_RUNNER_LOORE_SNAPSHOT_DIR to draw the Import screens")
        }
        let dir = URL(fileURLWithPath: path)
        try draw("import-page", AnyView(NavigationStack { ImportView() }), dir: dir)
        try draw("import-welcome-sheet", AnyView(ScrollView { ImportDataSection(compact: true).padding(24) }.loorePageBackground()),
                 dir: dir)
        let refused = ImportModel(app: app)
        refused.error = ImportFiles.oldDocMessage
        try draw("import-doc-refused", AnyView(ScrollView { ImportDataSection(model: refused).padding(24) }.loorePageBackground()),
                 dir: dir)
    }
}
