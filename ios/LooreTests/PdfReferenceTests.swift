import XCTest
@testable import Loore

// A PDF someone else wrote, saved from the "Save a reference" sheet (web
// `PdfReferenceUpload`; Peter, 2026-12-11: "we want the phone apps to mirror
// the web apps"): /import/analyze, then /import/confirm with whose_writing
// "someone_else", against a stub that refuses what the real routes refuse.

private let analyzeAnswer = """
{"files":[{"name":"paper.pdf","filename_without_ext":"paper","content":"# On Rivers\\n\\nRivers cut down through rock.",
 "size":44,"modified_at":"2026-12-01T10:00:00","token_count":11,"source_format":"pdf","pages":12,"chapters":3,
 "reference":{"title":"On Rivers","author":"A. Hydrologist","date":"2026-11-30T09:00:00","truncated":false,"char_cap":99000}}],
 "total_files":1,"total_tokens":11,"total_size":44,"errors":[]}
"""

@MainActor
final class PdfReferenceTests: StubbedAppTestCase {
    private var folder: URL!

    override func setUp() async throws {
        try await super.setUp()
        folder = FileManager.default.temporaryDirectory.appendingPathComponent("pdf-tests-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    }

    override func tearDown() async throws {
        try? FileManager.default.removeItem(at: folder)
        try await super.tearDown()
    }

    private func file(_ name: String, bytes: Int = 64) throws -> URL {
        let url = folder.appendingPathComponent(name)
        try (Data("%PDF-1.7\n".utf8) + Data(repeating: 0x20, count: bytes)).write(to: url)
        return url
    }

    /// The routes as the server has them: analyze takes a `zip_file` part;
    /// confirm wants `whose_writing` for a PDF and one PDF at a time as a
    /// reference (backend import_data.py).
    private func installRoutes(analyze: StubResponse = .json(200, analyzeAnswer),
                               confirm: StubResponse = .json(201, #"{"created":1,"reference_id":77,"truncated":false}"#)) {
        StubURLProtocol.install { request in
            switch request.url?.path(percentEncoded: true) ?? "" {
            case "/api/import/analyze":
                let text = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
                guard text.contains(#"name="zip_file""#) else { return .json(400, #"{"error":"No zip_file provided"}"#) }
                return analyze
            case "/api/import/confirm":
                let body = request.httpBody.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
                let files = body["files"] as? [[String: Any]] ?? []
                if files.contains(where: { $0["source_format"] as? String == "pdf" }) {
                    guard let whose = body["whose_writing"] as? String, ["mine", "someone_else"].contains(whose) else {
                        return .json(400, #"{"error":"Choose whose writing this is: yours, or someone else's."}"#)
                    }
                    if whose == "someone_else", files.count != 1 {
                        return .json(400, #"{"error":"Save one PDF at a time as a reference."}"#)
                    }
                }
                return confirm
            default:
                return .json(404, "{}")
            }
        }
    }

    // MARK: Reading

    func testAPDFIsReadAndItsSummaryShown() async throws {
        installRoutes()
        let model = PdfReferenceModel()
        await model.analyze(try file("paper.pdf"), api: app.api)
        XCTAssertEqual(calls, ["POST /api/import/analyze"])
        let request = try XCTUnwrap(StubURLProtocol.requests.first)
        XCTAssertTrue(request.value(forHTTPHeaderField: "Content-Type")?.hasPrefix("multipart/form-data; boundary=") == true)
        let sent = String(decoding: request.httpBody ?? Data(), as: UTF8.self)
        XCTAssertTrue(sent.contains(#"name="zip_file"; filename="paper.pdf""#))
        XCTAssertTrue(sent.contains("Content-Type: application/pdf"))
        XCTAssertTrue(sent.contains("%PDF-1.7"), "the file's bytes")
        let pdf = try XCTUnwrap(model.analyzed)
        XCTAssertNil(model.error)
        XCTAssertNil(model.stage)
        XCTAssertEqual(PdfReferenceCopy.summary(pdf), "“On Rivers” by A. Hydrologist, 12 pages, 3 chapters from its bookmarks.")
    }

    func testTheSummaryOfAOnePagePDFWithoutAuthorAndOfALongOne() throws {
        let one = try XCTUnwrap(PdfAnalysis(file: ["source_format": "pdf", "filename_without_ext": "scan", "pages": 1,
                                                    "chapters": 0, "reference": ["title": "", "truncated": false]]))
        XCTAssertEqual(PdfReferenceCopy.summary(one), "“scan”, 1 page.")
        let long = try XCTUnwrap(PdfAnalysis(file: ["source_format": "pdf", "pages": 400, "chapters": 0,
                                                     "reference": ["title": "A Book", "author": "B. Author",
                                                                   "truncated": true, "char_cap": 99_870]]))
        XCTAssertEqual(PdfReferenceCopy.summary(long),
                       "“A Book” by B. Author, 400 pages. This PDF is longer than a reference holds: only the first 99,870 characters are saved.")
        XCTAssertNil(PdfAnalysis(file: ["source_format": "markdown"]), "not a PDF's entry")
    }

    func testAFileThatIsNotAPDFIsRefusedWithoutARequest() async throws {
        installRoutes()
        let model = PdfReferenceModel()
        await model.analyze(try file("notes.txt"), api: app.api)
        XCTAssertEqual(model.error, "Choose a PDF file.")
        XCTAssertTrue(calls.isEmpty)
    }

    func testAnAnswerWithoutAPDFSaysLooreCouldNotReadIt() async throws {
        installRoutes(analyze: .json(200, #"{"files":[],"total_files":0,"errors":[]}"#))
        let model = PdfReferenceModel()
        await model.analyze(try file("paper.pdf"), api: app.api)
        XCTAssertEqual(model.error, "Loore could not read a PDF from this file.")
        XCTAssertNil(model.analyzed)
    }

    func testTheServersSentenceForAPDFItCannotRead() async throws {
        installRoutes(analyze: .json(400, #"{"error":"This PDF is protected with a password. Save a copy without one and upload that."}"#))
        let model = PdfReferenceModel()
        await model.analyze(try file("paper.pdf"), api: app.api)
        XCTAssertEqual(model.error, "This PDF is protected with a password. Save a copy without one and upload that.")
    }

    func testAFileLargerThanAnUploadTakesIsRefusedBeforeSending() async throws {
        installRoutes()
        let big = folder.appendingPathComponent("book.pdf")
        FileManager.default.createFile(atPath: big.path, contents: nil)
        let handle = try FileHandle(forWritingTo: big)
        try handle.truncate(atOffset: UInt64(ImportFiles.uploadLimit) + 1)   // sparse: no 200 MB written
        try handle.close()
        let model = PdfReferenceModel()
        await model.analyze(big, api: app.api)
        XCTAssertEqual(model.error, "This file is larger than 200 MB, the most Loore accepts in one upload.")
        XCTAssertTrue(calls.isEmpty)
    }

    func testTheWebsWordsWhenTheUploadFails() {
        func html(_ status: Int) -> APIError { APIError.from(status: status, contentType: "text/html", data: Data("<html></html>".utf8)) }
        XCTAssertEqual(PdfReferenceCopy.analyzeError(html(413)), "This file is too big to upload.")
        XCTAssertEqual(PdfReferenceCopy.analyzeError(html(504)),
                       "Reading this PDF took too long. Split it into smaller PDFs and upload them one by one.")
        XCTAssertEqual(PdfReferenceCopy.analyzeError(html(503)),
                       "Loore couldn't take the file just now. Please try again in a minute.")
        XCTAssertEqual(PdfReferenceCopy.analyzeError(html(500)),
                       "Something went wrong while reading this PDF. You can try again, or save it again as a PDF (Print, then Save as PDF) and upload that copy.")
        XCTAssertEqual(PdfReferenceCopy.analyzeError(.transport(code: NSURLErrorTimedOut, description: "timed out")),
                       "The upload took too long and was stopped. Large files on a slow connection can do this. Try again on Wi-Fi, or with a smaller PDF.")
        XCTAssertEqual(PdfReferenceCopy.analyzeError(.transport(code: NSURLErrorNotConnectedToInternet, description: "offline")),
                       "The file didn't reach Loore. Check your connection and try again. If the file is in Google Drive or another cloud app, download it to your phone first and pick it from Downloads.")
    }

    // MARK: Saving

    private func readPaper(_ model: PdfReferenceModel) async throws {
        await model.analyze(try file("paper.pdf"), api: app.api)
        XCTAssertNotNil(model.analyzed)
    }

    func testSaveSendsWhatWasReadAsSomeoneElsesAndANewReferenceIsSaved() async throws {
        installRoutes()
        let model = PdfReferenceModel()
        try await readPaper(model)
        let outcome = await model.save(api: app.api)
        XCTAssertEqual(outcome, .pdfSaved(id: 77, truncated: false))
        let body = try XCTUnwrap(body(of: "POST /api/import/confirm"))
        XCTAssertEqual(body["whose_writing"] as? String, "someone_else")
        XCTAssertEqual(body["import_type"] as? String, "separate_nodes")
        XCTAssertEqual(body["date_ordering"] as? String, "modified")
        XCTAssertEqual(body["privacy_level"] as? String, "private")
        XCTAssertNil(body["ai_usage"], "as the web: a reference never feeds the profile")
        let files = try XCTUnwrap(body["files"] as? [[String: Any]])
        XCTAssertEqual(files.count, 1)
        XCTAssertEqual(files.first?["content"] as? String, "# On Rivers\n\nRivers cut down through rock.")
        XCTAssertEqual((files.first?["reference"] as? [String: Any])?["title"] as? String, "On Rivers")
        XCTAssertNil(model.analyzed)
        XCTAssertNil(model.error)
        XCTAssertEqual(outcome?.toast?.text, "Saved")
    }

    func testTheStubRefusesAPDFWithoutWhoseWritingAsTheServerDoes() async throws {
        installRoutes()
        let pdf = try XCTUnwrap(PdfAnalysis(file: ["source_format": "pdf", "content": "x"]))
        var body = PdfReferenceModel.confirmBody(pdf)
        body["whose_writing"] = nil
        var request = APIRequest(.post, APIPath.importMarkdownConfirm)
        request.contentType = "application/json"
        request.body = try JSONSerialization.data(withJSONObject: body)
        do {
            _ = try await app.api.data(for: request)
            XCTFail("refused")
        } catch let error as APIError {
            XCTAssertEqual(error.serverMessage, "Choose whose writing this is: yours, or someone else's.")
        }
    }

    func testALongPDFSaysOnlyItsBeginningWasSaved() async throws {
        installRoutes(confirm: .json(201, #"{"created":1,"reference_id":78,"truncated":true}"#))
        let model = PdfReferenceModel()
        try await readPaper(model)
        let outcome = await model.save(api: app.api)
        XCTAssertEqual(outcome, .pdfSaved(id: 78, truncated: true))
        XCTAssertEqual(outcome?.toast?.text,
                       "Saved. The PDF was longer than a reference holds, so only its beginning was saved.")
        XCTAssertEqual(outcome?.toast?.seconds, 6)
    }

    func testThePDFSavedBeforeIsScrolledToOrOpened() async throws {
        installRoutes(confirm: .json(200, #"{"created":0,"skipped":1,"reference_id":40,"truncated":false}"#))
        let model = PdfReferenceModel()
        try await readPaper(model)
        let saved = await model.save(api: app.api)
        let outcome = try XCTUnwrap(saved)
        XCTAssertEqual(outcome, .pdfAlreadySaved(id: 40))
        XCTAssertEqual(outcome.toast?.text, "Already in your references")
        var listed = [try decode(ExternalItem.self, #"{"id":40,"source":"document","preview":"p","has_tts":false,"surfaced_count":0}"#)]
        let whenListed = outcome.apply(to: &listed)
        XCTAssertEqual(whenListed, .scrollTo(40))
        var none: [ExternalItem] = []
        let whenNotLoaded = outcome.apply(to: &none)
        XCTAssertEqual(whenNotLoaded, .open(40))
    }

    func testARefusedSaveKeepsWhatWasReadAndSaysWhy() async throws {
        installRoutes(confirm: .json(400, #"{"error":"This PDF has no text to save."}"#))
        let model = PdfReferenceModel()
        try await readPaper(model)
        let outcome = await model.save(api: app.api)
        XCTAssertEqual(outcome, .pdfRefused("This PDF has no text to save."))
        XCTAssertEqual(model.error, "This PDF has no text to save.")
        XCTAssertNotNil(model.analyzed, "Save can be pressed again")
        XCTAssertEqual(outcome?.lateRefusalToast, "Could not save the PDF. This PDF has no text to save.")
    }

    func testASaveWithoutTheServersWordsSaysItFailed() async throws {
        installRoutes(confirm: .html(500))
        let model = PdfReferenceModel()
        try await readPaper(model)
        let outcome = await model.save(api: app.api)
        XCTAssertEqual(outcome, .pdfRefused("Could not save the PDF. Please try again."))
        XCTAssertEqual(outcome?.lateRefusalToast, "Could not save the PDF. Please try again.", "not said twice")
    }

    func testCancelLeavesNothingRead() async throws {
        installRoutes()
        let model = PdfReferenceModel()
        try await readPaper(model)
        model.cancel()
        XCTAssertNil(model.analyzed)
        XCTAssertNil(model.error)
    }

    // MARK: The sheet

    /// A save closes the sheet and the list reloads with the new card on top;
    /// a refusal keeps the sheet; one that comes after the sheet was closed
    /// is a toast on References.
    func testTheSheetClosesOnASaveAndALateRefusalIsAToast() throws {
        let sheet = SaveLinkModel()
        sheet.openSheet()
        XCTAssertNil(sheet.sheetAnswered(.pdfRefused("This PDF has no text to save.")))
        XCTAssertTrue(sheet.sheetOpen, "a refusal stays in the sheet")
        XCTAssertNil(sheet.sheetAnswered(.pdfSaved(id: 77, truncated: false)))
        XCTAssertFalse(sheet.sheetOpen)
        let outcome = try XCTUnwrap(sheet.sheetDismissed())
        var items: [ExternalItem] = []
        let followUp = outcome.apply(to: &items)
        XCTAssertEqual(followUp, .reload(reveal: 77))

        sheet.openSheet()
        sheet.sheetOpen = false
        XCTAssertNil(sheet.sheetDismissed())
        let late = sheet.sheetAnswered(.pdfRefused("This PDF has no text to save."))
        XCTAssertEqual(late?.lateRefusalToast, "Could not save the PDF. This PDF has no text to save.")
    }

    func testTheEmptyScreenAndTheSheetSayAPDFAsTheWebDoes() {
        XCTAssertEqual(ReferencesView.emptyNoteText,
                       "Nothing saved yet. Save a link or a PDF, or add references from the sources below.")
        XCTAssertEqual(PdfReferenceCopy.introLead + PdfReferenceCopy.introLink + ".",
                       "Or save a PDF someone else wrote, such as a paper or a book. A PDF you wrote belongs on the Import page.")
    }
}
