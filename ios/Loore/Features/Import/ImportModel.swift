import Foundation
import Observation
import os

/// The four archive importers (web `ImportData`, map E §7.1).
enum ImportKind: String, CaseIterable, Identifiable, Sendable {
    case claude, chatgpt, markdown, twitter

    var id: String { rawValue }

    var buttonTitle: String {
        switch self {
        case .claude: return "Import Claude"
        case .chatgpt: return "Import ChatGPT"
        // A .zip of Markdown, one Markdown or text file, a Word document or a
        // PDF (web, 2026-12-11; one .md or .txt since the Beta walk).
        case .markdown: return "Import Markdown, Word (.docx) or PDF"
        case .twitter: return "Import Tweets"
        }
    }

    var analyzePath: String {
        switch self {
        case .claude: return APIPath.importClaudeAnalyze
        case .chatgpt: return APIPath.importChatGPTAnalyze
        case .markdown: return APIPath.importMarkdownAnalyze
        case .twitter: return APIPath.importTwitterAnalyze
        }
    }

    var confirmPath: String {
        switch self {
        case .claude: return APIPath.importClaudeConfirm
        case .chatgpt: return APIPath.importChatGPTConfirm
        case .markdown: return APIPath.importMarkdownConfirm
        case .twitter: return APIPath.importTwitterConfirm
        }
    }

    /// The web's fallback analyze error per importer.
    var analyzeError: String {
        switch self {
        case .claude: return "Error analyzing Claude export. Please try again."
        case .chatgpt: return "Error analyzing ChatGPT export. Please try again."
        case .markdown: return "Error analyzing import file. Please try again."
        case .twitter: return "Error analyzing Twitter export. Please try again."
        }
    }

    var confirmError: String {
        switch self {
        case .claude: return "Error importing Claude data. Please try again."
        case .chatgpt: return "Error importing ChatGPT data. Please try again."
        case .markdown: return "Error importing data. Please try again."
        case .twitter: return "Error importing Twitter data. Please try again."
        }
    }
}

/// What an analyze call found (kept for the confirm, as the web does).
struct ImportAnalysis {
    let kind: ImportKind
    /// The analyze answer as JSON objects: markdown's `files` are posted back;
    /// Twitter, Claude and ChatGPT answer with an `import_token` (the archive
    /// stays on the server and the confirm starts a background job).
    let raw: [String: Any]

    private func int(_ key: String) -> Int { (raw[key] as? NSNumber)?.intValue ?? 0 }

    var totalFiles: Int { int("total_files") }
    var totalSize: Int { int("total_size") }
    var totalTokens: Int { int("total_tokens") }
    var totalConversations: Int { int("total_conversations") }
    var totalMessages: Int { int("total_messages") }
    /// Server-written lines about parts of the export that were not imported.
    var notices: [String] { (raw["notices"] as? [String]) ?? [] }
    var importToken: String? { raw["import_token"] as? String }
    /// The analyzed PDF (a PDF is always uploaded alone): it goes in as the
    /// person's own writing (`whose_writing: "mine"`).
    var pdfFile: [String: Any]? {
        (raw["files"] as? [[String: Any]])?.first { $0["source_format"] as? String == "pdf" }
    }
    /// Files the server left out, one line per message ("a.pdf, b.pdf: …"),
    /// in the order the messages first appear (web: grouped the same way).
    var errorLines: [String] {
        let errors = (raw["errors"] as? [[String: Any]]) ?? []
        var order: [String] = []
        var names: [String: [String]] = [:]
        for item in errors {
            let message = item["error"] as? String ?? ""
            if names[message] == nil { order.append(message) }
            names[message, default: []].append(item["name"] as? String ?? "")
        }
        return order.map { "\(names[$0, default: []].joined(separator: ", ")): \($0)" }
    }
    var totalTweets: Int { int("total_tweets") }
    var originalCount: Int { int("original_count") }
    var replyCount: Int { int("reply_count") }
    var skippedRetweets: Int { int("skipped_retweets") }
    var originalTokens: Int { int("original_tokens") }
}

/// The rebuild question after a re-import set entries already in Loore to
/// None (#625, Peter 2026-11-11): the profile may include them, not
/// necessarily. The server asks it (`ask_profile_rebuild`) only when the
/// profile in use may hold them; the texts are the web's
/// (`ProfileRebuildQuestion.js`). Two equal answers; "Rebuild" sends the
/// token back, "Keep" and OK without an answer send nothing.
struct ProfileRebuildQuestion: Equatable {
    let token: String
    let entries: Int

    init?(_ object: Any?) {
        guard let object = object as? [String: Any], let token = object["token"] as? String, !token.isEmpty
        else { return nil }
        self.token = token
        entries = (object["entries"] as? NSNumber)?.intValue ?? 0
    }

    private var many: Bool { entries != 1 }
    private var them: String { many ? "them" : "it" }

    static let title = "Rebuild your profile?"
    static let yes = "Rebuild my profile"
    static let no = "Keep my profile as it is"
    static let savedNo = "Your profile stays as it is."

    var lines: [String] {
        let count = "\(jsLocaleNumber(entries)) \(many ? "entries" : "entry")"
        return [
            "This import set \(count) that \(many ? "were" : "was") already in Loore to None, so AI no longer reads \(them).",
            "Your current profile may still include what \(many ? "they say" : "it says"), if it was built while AI could read \(them). It may also not: for example, if you set \(them) to None soon after you first imported \(them).",
            "A rebuild reads your writing again from the oldest of \(many ? "these entries" : "this entry") on, without \(them). The part of your profile from before \(them) stays as it is.",
        ]
    }

    var savedYes: String { "Your profile will be rebuilt without \(many ? "these entries" : "this entry")." }
}

/// The "Import Finished" numbers (`created`, `skipped`, `restored`, `updated`, `empty`).
struct ImportResult: Equatable {
    var created = 0
    var skipped = 0
    var restored = 0
    var updated = 0
    var empty = 0
    /// Items whose settings only their last entry took (#638), told in a note.
    var partlyUpdated = 0
    /// Set when a job queued by an older app asked for Public or Circles and
    /// was imported as private (#677).
    var privateNote: String?
    var profileUpdateTaskId: String?
    /// ChatGPT/Claude: the numbers count messages, while the confirm dialog
    /// counted conversations; `archiveSummary` names both.
    var countsMessages = false
    var archiveSummary: String?
    /// `ask_profile_rebuild` (#625), or nil.
    var rebuildQuestion: ProfileRebuildQuestion?
    /// Tweets Loore fetched through the X API that stay at Chat although the
    /// import asked for Train (`kept_from_train`, #689).
    var keptFromTrain = 0
    /// A one-file import's entry (`entry_id`): "Open the entry" opens it.
    var entryId: Int?

    init(_ object: [String: Any]) {
        func int(_ key: String) -> Int { (object[key] as? NSNumber)?.intValue ?? 0 }
        entryId = (object["entry_id"] as? NSNumber)?.intValue
        created = int("created")
        skipped = int("skipped")
        restored = int("restored")
        updated = int("updated")
        empty = int("empty")
        partlyUpdated = int("partly_updated")
        keptFromTrain = int("kept_from_train")
        privateNote = object["private_note"] as? String
        profileUpdateTaskId = object["profile_update_task_id"] as? String
        rebuildQuestion = ProfileRebuildQuestion(object["ask_profile_rebuild"])
    }

    /// The line for the X posts kept at Chat (web `keptFromTrainNote`).
    static func keptFromTrainNote(_ count: Int) -> String? {
        guard count > 0 else { return nil }
        let posts = count == 1 ? "1 post that Loore fetched from X stays"
            : "\(count.formatted()) posts that Loore fetched from X stay"
        return "\(posts) at Chat. \(PrivacySelectorView.trainRefusedMessage)"
    }

    init(created: Int = 0, skipped: Int = 0, restored: Int = 0, updated: Int = 0, empty: Int = 0) {
        self.created = created
        self.skipped = skipped
        self.restored = restored
        self.updated = updated
        self.empty = empty
    }

    /// Imported always; Restored, Updated, Skipped and "No text" when > 0.
    var stats: [(label: String, value: Int, highlight: Bool)] {
        [("Imported", created, created > 0), ("Restored", restored, restored > 0), ("Updated", updated, updated > 0),
         ("Skipped", skipped, false), ("No text", empty, false)]
            .filter { $0.0 == "Imported" || $0.1 > 0 }
            .map { (countsMessages && $0.0 != "No text" ? "Messages \($0.0.lowercased())" : $0.0, $0.1, $0.2) }
    }

    var notes: [String] {
        let summary = (archiveSummary.map { [$0] } ?? [])
            + (Self.keptFromTrainNote(keptFromTrain).map { [$0] } ?? [])
            + (privateNote.map { [$0] } ?? [])
        if created == 0 && restored == 0 && updated == 0 {
            return summary + ["Everything in this archive was already imported — nothing new was added."]
        }
        var out: [String] = summary
        if updated > 0 {
            out.append("Updated items were already imported; their AI-usage setting now matches this import.")
        }
        if partlyUpdated > 0 {
            let one = partlyUpdated == 1
            out.append("\(partlyUpdated) \(one ? "item" : "items") could be updated only in part: "
                + "\(one ? "its last entry" : "the last entry of each") now has these settings, but Loore could not "
                + "confirm which entries before it belong to the same document or message, so those kept their own. "
                + "You can change them on each entry.")
        }
        if skipped > 0 { out.append("Skipped items were already imported and left untouched.") }
        if empty > 0 {
            out.append("Posts with no text — usually media-only tweets — were not imported. There was nothing to write.")
        }
        return out
    }
}

/// The import flow: pick → (extract) → analyze → confirm dialog → confirm
/// (→ task polling for Twitter, Claude and ChatGPT) → 409 restore-or-skip →
/// "Import Finished". One document that is not an archive skips the confirm
/// dialog (`direct`).
@MainActor
@Observable
final class ImportModel {
    enum Stage: Equatable { case extracting, analyzing, importing }

    static let stageLabels: [Stage: String] = [.extracting: "Extracting…", .analyzing: "Analyzing…", .importing: "Importing…"]
    /// A confirm that outlives nginx's 60 s window (design doc §10).
    static let timeoutMessage = "The import took longer than the connection allows. It may still finish on the server: check your Log in a few minutes before importing again (a repeat skips what already arrived)."
    static let lostTrackMessage = "Lost track of the import — check your Log to see whether it finished."
    static let continuesMessage = "The import continues in the background. Check your Log in a few minutes."
    /// A background import (Twitter, Claude, ChatGPT) whose status shows no
    /// progress for this long stops being polled (the web polls until the page is
    /// reloaded). Heuristic chosen for the app, not taken from the web or the backend.
    static let taskStallLimit: TimeInterval = 10 * 60

    private let app: AppState
    private let log = Logger(subsystem: "org.loore.app", category: "import")

    private(set) var stage: Stage?
    var error: String?
    /// The importer whose file picker is open. Kept apart from `showingPicker`:
    /// SwiftUI sets the picker's `isPresented` to false *before* it calls
    /// `onCompletion`, so the kind must not be cleared with it.
    private(set) var picking: ImportKind?
    /// Drives the system file picker.
    var showingPicker = false
    var analysis: ImportAnalysis?
    var importType = "separate_nodes"
    var dateOrdering = "modified"
    var includeReplies = false
    /// One document (Markdown, text, Word, PDF) imported as soon as it was
    /// analyzed, with no confirm dialog (Peter, 2026-12-15): private, at the
    /// account's AI usage, which the server applies (no choice is sent). The
    /// analysis stays for the deleted-content question's retry.
    private(set) var direct = false
    /// Under the documents button where the Import page's intro is not above it
    /// (Welcome's sheet; web `DOCUMENTS_OWN_WRITING_*`): one document is imported
    /// as soon as it is picked, so whose writing it is is said before the pick.
    static let documentsOwnWritingLead = "Loore imports documents as your own writing. If someone else wrote it, save it on "
    static let documentsOwnWritingTail = " instead."
    /// Imports are always private (#677): no choice, this line in its place. Same wording as the web.
    static let privacyNote = "Imported entries are private. You can share or publish the ones you choose afterwards."
    /// Starts at the account's AI usage setting (#593, as the web), again each
    /// time a confirm dialog opens; the value shown is the value sent.
    var aiUsage: AIUsage = .off
    private(set) var progress: (done: Int, total: Int)?
    /// `409 deleted_content_matches`: the count to show; the retry repeats the confirm.
    var deletedMatches: Int?
    var result: ImportResult?
    /// The answer to the result's rebuild question (#625): nil until answered.
    /// `skipped`: the server started nothing (the question was answered
    /// already, or the profile is being updated or changed since) and says why.
    enum RebuildAnswer: Equatable { case sending, rebuilding, kept, skipped(String), failed(String) }
    var rebuildAnswer: RebuildAnswer?
    /// A queued background import is being polled: the dialog can be closed meanwhile.
    private(set) var pollingTask = false
    /// Polling cadence and the stall limit (tests shorten them).
    var pollInterval: TimeInterval = 1.5
    var stallLimit: TimeInterval = ImportModel.taskStallLimit
    private var pollGeneration = 0

    init(app: AppState) {
        self.app = app
        aiUsage = accountAIUsage
    }

    /// The account's AI usage setting; None while the account isn't known.
    private var accountAIUsage: AIUsage { app.user?.defaultAIUsage ?? .off }

    var busy: Bool { stage != nil }

    // MARK: Pick and analyze

    func openPicker(_ kind: ImportKind) {
        picking = kind
        showingPicker = true
    }

    /// The file picker's `onCompletion`: the picked file and the importer it was opened for.
    func pickerFinished(_ outcome: Result<URL, Error>) -> (url: URL, kind: ImportKind)? {
        let kind = picking
        picking = nil
        guard let kind, case .success(let url) = outcome else { return nil }
        return (url, kind)
    }

    func picked(_ url: URL, kind: ImportKind) async {
        error = nil
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let directory: URL
        do {
            directory = try ImportFiles.workDirectory()
        } catch {
            self.error = kind.analyzeError
            return
        }
        defer { try? FileManager.default.removeItem(at: directory) }

        var parts: [(filename: String, source: URL)] = [(url.lastPathComponent, url)]
        var field = "zip_file"
        var mime = "application/zip"
        var fields: [(name: String, value: String)] = []
        var isPDF = false
        if kind == .markdown {
            // A .zip of Markdown, one Markdown or text file, a Word document
            // or a PDF, as one file (web `handleImportFile`). An old .doc is
            // refused before any upload.
            let name = url.lastPathComponent
            let ext = (name as NSString).pathExtension.lowercased()
            if ext == "doc" {
                fail(ImportFiles.oldDocMessage)
                return
            }
            isPDF = ext == "pdf"
            mime = ImportFiles.mimeType(forExtension: ext)
            // One Markdown or text file goes with its own time (web
            // `last_modified`), as a zip entry's time dates a file in a zip.
            if ImportFiles.isSingleTextFile(extension: ext), let time = ImportFiles.lastModifiedField(of: url) {
                fields = [("last_modified", time)]
            }
            stage = .analyzing
            do {
                // A copy inside the app first (a file from Files or iCloud is
                // readable only inside its security-scoped access); a .docx
                // goes without its pictures, which the server never reads.
                let source = try await Task.detached(priority: .userInitiated) { () throws -> URL in
                    let copy = try ImportFiles.copyPicked(url, into: directory)
                    return ext == "docx" ? (ImportFiles.docxWithoutMedia(copy, into: directory) ?? copy) : copy
                }.value
                parts = [(name, source)]
            } catch {
                fail(ImportFiles.fileReadMessage)
                return
            }
        }
        if kind == .claude || kind == .chatgpt {
            stage = .extracting
            do {
                let extracted = try await Task.detached(priority: .userInitiated) {
                    try ImportFiles.extractConversations(from: url, into: directory, includeExtras: kind == .chatgpt)
                }.value
                parts = extracted.map { ($0.lastPathComponent, $0) }
            } catch let failure as ImportFiles.Failure {
                fail(ImportFiles.message(failure, kind: kind))
                return
            } catch {
                fail(ImportFiles.message(.unreadableZip, kind: kind))
                return
            }
            field = "conversations_file"
            mime = "application/json"
        }
        // The limit applies to the whole request: all shards together.
        if parts.reduce(0, { $0 + ImportFiles.fileSize($1.source) }) > ImportFiles.uploadLimit {
            fail(ImportFiles.message(.tooLarge, kind: kind))
            return
        }
        stage = .analyzing
        do {
            let (fieldValue, mimeType, uploadParts, formFields) = (field, mime, parts, fields)
            let body = try await Task.detached(priority: .userInitiated) {
                try ImportFiles.multipartBody(field: fieldValue, mimeType: mimeType, parts: uploadParts,
                                              fields: formFields, into: directory)
            }.value
            var request = APIRequest(.post, kind.analyzePath)
            request.contentType = body.contentType
            request.timeout = 300
            let (data, _) = try await app.api.upload(request, fromFile: body.url)
            guard let object = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                throw APIError.decoding("import analyze")
            }
            analysis = ImportAnalysis(kind: kind, raw: object)
            importType = "separate_nodes"
            aiUsage = accountAIUsage
            stage = nil
            // One document, not an archive: imported now, no dialog.
            if kind == .markdown,
               ImportFiles.isSingleDocument(extension: (url.lastPathComponent as NSString).pathExtension) {
                direct = true
                await confirm()
            }
        } catch let failure as APIError {
            fail(kind == .markdown ? ImportFiles.documentAnalyzeMessage(failure, pdf: isPDF)
                 : analyzeMessage(failure, kind: kind))
        } catch {
            fail(kind.analyzeError)
        }
    }

    /// ChatGPT's richer analyze errors; the others use the server text or a fallback.
    func analyzeMessage(_ error: APIError, kind: ImportKind) -> String {
        let body = error.body
        if kind == .chatgpt {
            if let message = body?.error ?? body?.details {
                if let details = body?.details, let main = body?.error { return "\(main): \(details)" }
                return message
            }
            if let status = error.status {
                if status == 413 { return "conversations.json is too large to upload. Please contact support." }
                return "Error analyzing ChatGPT export (HTTP \(status)). Please try again."
            }
            return "Error analyzing ChatGPT export. The request did not reach the server — check your connection."
        }
        return error.serverMessage ?? kind.analyzeError
    }

    // MARK: Confirm

    func cancel() {
        guard !busy else { return }
        analysis = nil
        direct = false
    }

    /// The PDF sentence's "References": nothing is imported, the dialog closes,
    /// and so does a sheet that holds the importer (Welcome's, `close`), then
    /// References opens once the dialog's cover has gone.
    func leaveForReferences(close: (() -> Void)?, open: @escaping @MainActor () -> Void) {
        cancel()
        close?()
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 350_000_000)
            open()
        }
    }

    /// The confirm body the web sends for this importer. A `direct` import (one
    /// document, no dialog) sends no choices: the server gives the entry the
    /// account's AI usage, so an account at None sends nothing to a model.
    func confirmBody(_ analysis: ImportAnalysis, onDeleted: String?) -> [String: Any] {
        var body: [String: Any] = ["privacy_level": "private"]
        if !direct { body["ai_usage"] = aiUsage.rawString }
        switch analysis.kind {
        case .claude, .chatgpt:
            body["import_token"] = analysis.importToken ?? ""
        case .markdown:
            body["files"] = analysis.raw["files"] ?? []
            if !direct {
                body["import_type"] = importType
                body["date_ordering"] = dateOrdering
            }
            // The server asks every PDF whose writing it is; here it is the
            // person's own (a PDF someone else wrote is saved on References).
            if analysis.pdfFile != nil { body["whose_writing"] = "mine" }
        case .twitter:
            body["import_token"] = analysis.importToken ?? ""
            body["import_type"] = importType
            body["include_replies"] = includeReplies
        }
        if let onDeleted { body["on_deleted"] = onDeleted }
        return body
    }

    func confirm(onDeleted: String? = nil) async {
        guard let analysis, !busy else { return }
        stage = .importing
        progress = nil
        error = nil
        let directory = try? ImportFiles.workDirectory()
        defer { if let directory { try? FileManager.default.removeItem(at: directory) } }
        do {
            let json = try JSONSerialization.data(withJSONObject: confirmBody(analysis, onDeleted: onDeleted))
            var request = APIRequest(.post, analysis.kind.confirmPath)
            request.contentType = "application/json"
            request.timeout = 90
            let data: Data
            if let directory {
                let file = directory.appendingPathComponent("confirm.json")
                try json.write(to: file)
                data = try await app.api.upload(request, fromFile: file).0
            } else {
                request.body = json
                data = try await app.api.data(for: request).0
            }
            let object = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
            if analysis.kind != .markdown, let taskId = object["task_id"] as? String {
                // Twitter, Claude, ChatGPT: the confirm queued a job (a second
                // confirm of a running Claude/ChatGPT import answers with its id).
                progress = (0, (object["total"] as? NSNumber)?.intValue ?? 0)
                await pollTask(taskId, kind: analysis.kind)
            } else {
                finish(ImportResult(object))
            }
        } catch let failure as APIError {
            if failure.status == 409, failure.body?.error == "deleted_content_matches" {
                deletedMatches = failure.body?.extra["deleted_matches"]?.intValue ?? 0
                stage = nil
                return
            }
            if failure.status == 504 || failure.status == 502 || (failure.isOffline && isTimeout(failure)) {
                fail(Self.timeoutMessage)
            } else {
                fail(failure.serverMessage ?? analysis.kind.confirmError)
            }
        } catch {
            fail(analysis.kind.confirmError)
        }
    }

    private func isTimeout(_ error: APIError) -> Bool {
        if case .transport(let code, _) = error { return code == NSURLErrorTimedOut }
        return false
    }

    /// `GET /api/import/status/<task>` every 1.5 s, until the task ends, the user
    /// closes the dialog (`closeWhilePolling`), or nothing changes for `stallLimit`.
    private func pollTask(_ taskId: String, kind: ImportKind) async {
        pollGeneration += 1
        let generation = pollGeneration
        pollingTask = true
        defer { if generation == pollGeneration { pollingTask = false } }
        var lastChange = Date()
        var lastSeen: String?
        while !Task.isCancelled {
            do {
                let status: [String: JSONValue] = try await app.api.get(APIPath.importStatus(taskId), poll: true)
                guard generation == pollGeneration else { return }
                switch status["status"]?.stringValue {
                case "completed":
                    let resultObject = (try? JSONSerialization.jsonObject(
                        with: JSONEncoder().encode(status["result"] ?? .object([:])))) as? [String: Any] ?? [:]
                    finish(ImportResult(resultObject))
                    return
                case "failed":
                    fail(status["error"]?.stringValue ?? kind.confirmError)
                    return
                case "running":
                    progress = (status["done"]?.intValue ?? 0, status["total"]?.intValue ?? progress?.total ?? 0)
                default:
                    break
                }
                let seen = "\(status["status"]?.stringValue ?? "")|\(status["done"]?.intValue ?? -1)"
                if seen != lastSeen {
                    lastSeen = seen
                    lastChange = Date()
                } else if Date().timeIntervalSince(lastChange) >= stallLimit {
                    fail(Self.lostTrackMessage)
                    return
                }
            } catch {
                guard generation == pollGeneration else { return }
                fail(Self.lostTrackMessage)
                return
            }
            try? await Task.sleep(nanoseconds: UInt64(pollInterval * 1_000_000_000))
            guard generation == pollGeneration else { return }
        }
    }

    /// Close on the confirm dialog while a background import is polled: the
    /// import keeps running on the server; the app stops watching it.
    func closeWhilePolling() {
        guard pollingTask else { return }
        pollGeneration += 1
        pollingTask = false
        analysis = nil
        stage = nil
        progress = nil
        error = nil
        app.toasts.show(Self.continuesMessage)
    }

    /// "Restore deleted content" / "Keep it deleted": retry with `on_deleted`.
    /// "Cancel import" of a direct import drops it (there is no dialog to go back to).
    func resolveDeleted(_ choice: String?) async {
        deletedMatches = nil
        guard let choice else {
            if direct {
                analysis = nil
                direct = false
            }
            return
        }
        await confirm(onDeleted: choice)
    }

    /// The rebuild question's answer (#625): a yes posts the token, a no
    /// sends nothing.
    func answerRebuild(_ rebuild: Bool) async {
        guard let question = result?.rebuildQuestion, rebuildAnswer != .sending else { return }
        guard rebuild else {
            rebuildAnswer = .kept
            return
        }
        rebuildAnswer = .sending
        do {
            let answer: [String: JSONValue] = try await app.api.post(
                APIPath.importProfileRebuild, json: .object(["token": .string(question.token)]))
            if answer["status"]?.stringValue == "skipped", let message = answer["message"]?.stringValue {
                rebuildAnswer = .skipped(message)
            } else {
                rebuildAnswer = .rebuilding
            }
        } catch let failure as APIError {
            rebuildAnswer = .failed(failure.serverMessage ?? "Couldn't start the rebuild. Please try again.")
        } catch {
            rebuildAnswer = .failed("Couldn't start the rebuild. Please try again.")
        }
    }

    private func finish(_ outcome: ImportResult) {
        var outcome = outcome
        if let analysis, analysis.kind == .claude || analysis.kind == .chatgpt, analysis.totalConversations > 0 {
            outcome.countsMessages = true
            let conversations = analysis.totalConversations
            outcome.archiveSummary = "These numbers count messages. Your archive has \(jsLocaleNumber(conversations)) conversation\(conversations == 1 ? "" : "s")"
                + (analysis.totalMessages > 0 ? " with \(jsLocaleNumber(analysis.totalMessages)) messages." : ".")
        }
        analysis = nil
        direct = false
        stage = nil
        progress = nil
        error = nil
        rebuildAnswer = nil
        result = outcome
        log.info("import finished: created \(outcome.created), skipped \(outcome.skipped)")
    }

    private func fail(_ message: String) {
        error = message
        stage = nil
        progress = nil
        // A direct import has no dialog to show the message in: the page shows it.
        if direct {
            analysis = nil
            direct = false
        }
    }

    /// "Open the entry" on "Import Finished" (one file): the result closes as OK
    /// closes it, then the sheet that holds the importer (Welcome's, `close`), and
    /// the entry opens once the cover has gone.
    func openEntry(_ id: Int, close: (() -> Void)?, open: @escaping @MainActor (Int) -> Void) async {
        await acknowledgeResult()
        close?()
        try? await Task.sleep(nanoseconds: 350_000_000)
        open(id)
    }

    /// OK on "Import Finished": the web reloads the page; the app refetches the
    /// user (which starts the profile watcher when a build was handed off).
    func acknowledgeResult() async {
        let started = result?.profileUpdateTaskId != nil
        result = nil
        rebuildAnswer = nil
        app.signals.post(.logChanged)
        await app.loadUser()
        if started { app.profileWatcher.start() }
    }
}
