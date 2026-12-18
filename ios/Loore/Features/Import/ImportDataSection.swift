import SwiftUI
import UniformTypeIdentifiers

/// The four archive importers with their dialogs (web `ImportData`): file
/// picker, extract/analyze stages, the confirm dialogs with the AI
/// usage (import defaults: Private, None), the deleted-content question and
/// "Import Finished".
struct ImportDataSection: View {
    /// In the Welcome sheet: same options, no page chrome.
    var compact = false
    /// Closes the sheet that holds the importer (Welcome's), before a link in
    /// it opens another page; nil on the Import page.
    var close: (() -> Void)?

    @Environment(AppState.self) private var app
    @State private var model: ImportModel?

    init(compact: Bool = false, model: ImportModel? = nil, close: (() -> Void)? = nil) {
        self.compact = compact
        self.close = close
        // A test can draw a given model (a confirm dialog on show).
        _model = State(initialValue: model)
    }

    var body: some View {
        Group {
            if let model {
                // The own-tweets offer is on the Import page only, not the
                // Welcome sheet (web: `inline`).
                ImportOptions(model: model, compact: compact, close: close, ownTweets: OwnTweetsText.offer(
                    handle: app.user?.ownTweetsHandle, signedIn: app.user != nil, compact: compact))
            } else {
                Color.clear.frame(height: 1)
            }
        }
        .onAppear { if model == nil { model = ImportModel(app: app) } }
    }
}

extension ImportKind {
    /// What the system file picker offers (web `accept`): the Markdown, Word
    /// or PDF importer takes a .zip, one Markdown or text file, a .docx, a .doc
    /// (refused with a sentence before uploading, as the web) and a .pdf; the
    /// others a .zip.
    var pickerTypes: [UTType] {
        guard self == .markdown else { return [.zip] }
        return [.zip, .plainText, .pdf]
            + ["net.daringfireball.markdown", "org.openxmlformats.wordprocessingml.document", "com.microsoft.word.doc"]
            .compactMap { UTType($0) }
    }
}

private struct ImportOptions: View {
    @Bindable var model: ImportModel
    /// Welcome's sheet: no Import page intro above, so the documents line shows.
    var compact = false
    var close: (() -> Void)?
    /// Above the file importers (A.184): the card for the X account Loore knows
    /// is the person's, or the line pointing to Connect X.
    var ownTweets: OwnTweetsText.Offer = .nothing
    @Environment(AppState.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 9.6) {
            switch ownTweets {
            case .card(let handle):
                OwnTweetsCard(model: model, handle: handle)
                    .padding(.bottom, 9.6)
            case .hint:
                OwnTweetsHint()
                    .padding(.bottom, 9.6)
            case .nothing:
                EmptyView()
            }
            if let error = model.error {
                Text(error)
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.accent)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("import.error")
            }
            if model.busy && model.analysis == nil {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small).tint(LooreColor.textSecondary)
                    Text(model.stage.flatMap { ImportModel.stageLabels[$0] } ?? "Working…")
                }
                .font(LooreFont.sans(14.7, .light))
                .foregroundStyle(LooreColor.textSecondary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 14)
                .accessibilityIdentifier("import.stage")
            } else {
                #if DEBUG
                // UI tests: `-LooreDebugImportFile <path> -LooreDebugImportKind markdown|claude|chatgpt|twitter`
                // stands in for the system file picker.
                if let path = UserDefaults.standard.string(forKey: "LooreDebugImportFile"),
                   let kind = UserDefaults.standard.string(forKey: "LooreDebugImportKind").flatMap(ImportKind.init) {
                    Button("Debug: import \((path as NSString).lastPathComponent)") {
                        Task { await model.picked(URL(fileURLWithPath: path), kind: kind) }
                    }
                    .disabled(!model.fileImportersEnabled)
                    .font(LooreFont.meta)
                    .accessibilityIdentifier("import.debugFile")
                }
                #endif
                ForEach(ImportKind.fileKinds) { kind in
                    Button { model.openPicker(kind) } label: {
                        Text(kind.buttonTitle)
                            .font(LooreFont.sans(14.7, .light))
                            .foregroundStyle(LooreColor.textSecondary)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 14)
                            .padding(.horizontal, 20)
                            .overlay(RoundedRectangle(cornerRadius: LooreRadius.small).strokeBorder(LooreColor.border))
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    // Not while "Fetch my tweets" runs (web parity, A.184).
                    .disabled(!model.fileImportersEnabled)
                    .opacity(model.fileImportersEnabled ? 1 : 0.6)
                    .accessibilityIdentifier("import.\(kind.rawValue)")
                    if kind == .markdown && compact {
                        documentsOwnWriting
                    }
                }
            }
        }
        .fileImporter(isPresented: $model.showingPicker,
                      allowedContentTypes: (model.picking ?? .claude).pickerTypes) { outcome in
            guard let pick = model.pickerFinished(outcome) else { return }
            Task { await model.picked(pick.url, kind: pick.kind) }
        }
        // One presenter whose content switches (chained dialogs, PROGRESS.md M2 note).
        .looreDialog(isPresented: Binding(get: { model.analysis != nil || model.result != nil },
                                          set: { shown in
                                              guard !shown else { return }
                                              if model.result != nil { Task { await model.acknowledgeResult() } }
                                          }),
                     dismissOnBackdropTap: model.result != nil) {
            if let result = model.result {
                ImportFinishedDialog(result: result, rebuildAnswer: model.rebuildAnswer,
                                     onRebuild: { yes in Task { await model.answerRebuild(yes) } },
                                     onOpenEntry: { id in
                                         let app = app
                                         Task {
                                             await model.openEntry(id, close: close) { app.open(.thread(id: $0, awaitLLM: nil)) }
                                         }
                                     }) {
                    Task { await model.acknowledgeResult() }
                }
            } else if let count = model.deletedMatches {
                DeletedContentDialog(count: count) { choice in
                    Task { await model.resolveDeleted(choice) }
                }
            } else if let analysis = model.analysis {
                ConfirmImportDialog(model: model, analysis: analysis)
            }
        }
    }

    /// Under the documents button in Welcome's sheet (web: the Welcome picker's
    /// line): a single document's dialog does not say whose writing it is, so it
    /// is said where it is picked. "References" closes the sheet, then opens
    /// References.
    private var documentsOwnWriting: some View {
        (Text(ImportModel.documentsOwnWritingLead)
         + Text("[References](loore-app://references)").foregroundColor(LooreColor.accent)
         + Text(ImportModel.documentsOwnWritingTail))
            .font(LooreFont.sans(13, .light))
            .foregroundStyle(LooreColor.textMuted)
            .multilineTextAlignment(.center)
            .frame(maxWidth: .infinity)
            .fixedSize(horizontal: false, vertical: true)
            .environment(\.openURL, OpenURLAction { _ in
                let app = app
                // At the PDF part of the "+" sheet, inside "Add from other
                // sources" since 2026-12-16 (web `/references#pdf`).
                model.leaveForReferences(close: close) { app.open(.references(anchor: "pdf")) }
                return .handled
            })
            .accessibilityIdentifier("import.documentsOwnWriting")
    }
}

/// Serif title and the short accent rule (web `ModalTitle`).
private struct ImportDialogTitle: View {
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(text)
                .font(LooreFont.dialogTitle)
                .foregroundStyle(LooreColor.textPrimary)
            Rectangle().fill(LooreColor.accent.opacity(0.6)).frame(width: 32, height: 1)
        }
    }
}

/// "Confirm Import" / "Confirm Claude Import" / "Confirm ChatGPT Import" / "Confirm Twitter Import".
private struct ConfirmImportDialog: View {
    @Bindable var model: ImportModel
    let analysis: ImportAnalysis

    var body: some View {
        LooreDialogCard {
            ImportDialogTitle(text: title)
            summary
            // One document: the number of tokens, privacy and AI usage only
            // (Peter, 2026-12-15); it is one entry, so no Import Type or Date Ordering.
            if (analysis.kind == .markdown && !model.singleDocument) || analysis.kind.isTweets {
                // The archive file only: one's own tweets from the Community
                // Archive always include replies (Peter, 2026-12-18).
                if analysis.kind == .twitter {
                    Button { model.includeReplies.toggle() } label: {
                        HStack(spacing: 8) {
                            Image(systemName: model.includeReplies ? "checkmark.square" : "square")
                                .accessibilityHidden(true)
                            Text("Include replies (\(analysis.replyCount))")
                        }
                        .accessibilityAddTraits(.isToggle)
                        .accessibilityValue(model.includeReplies ? "On" : "Off")
                        .font(LooreFont.sans(14.4, .light))
                        .foregroundStyle(LooreColor.textSecondary)
                    }
                    .buttonStyle(.plain)
                    .accessibilityValue(model.includeReplies ? "Checked" : "Not checked")
                }
                radioGroup("Import Type", selection: $model.importType, options: [
                    ("separate_nodes", analysis.kind.isTweets
                        ? "Import as separate top-level nodes (one node per tweet)"
                        : "Import as separate top-level nodes (one thread per file)"),
                    ("single_thread", analysis.kind.isTweets
                        ? "Import as a single thread (all tweets connected sequentially)"
                        : "Import as a single thread (all files connected sequentially)"),
                ])
                if analysis.kind == .markdown {
                    radioGroup("Date Ordering", selection: $model.dateOrdering, options: [
                        ("modified", "Order by modification date"),
                        ("created", "Order by creation date"),
                    ])
                }
            }
            PrivacySelectorView(privacy: .constant(.private), aiUsage: $model.aiUsage, disabled: model.busy,
                                privacyNote: ImportModel.privacyNote)
            if let error = model.error {
                Text(error).font(LooreFont.sans(13.6, .light)).foregroundStyle(LooreColor.accent)
            }
            HStack(spacing: 10) {
                Button {
                    Task { await model.confirm() }
                } label: {
                    if model.busy {
                        HStack(spacing: 6) {
                            ProgressView().controlSize(.mini).tint(LooreColor.accent)
                            Text(progressLabel)
                        }
                    } else {
                        Text("Confirm Import")
                    }
                }
                .buttonStyle(.loorePrimary)
                .disabled(model.busy)
                .accessibilityIdentifier("import.confirm")
                if model.pollingTask {
                    // The import is queued on the server: closing only stops watching it.
                    Button("Close") { model.closeWhilePolling() }
                        .buttonStyle(.looreOutline)
                        .accessibilityIdentifier("import.closePolling")
                } else {
                    Button("Cancel") { model.cancel() }
                        .buttonStyle(.looreOutline)
                        .disabled(model.busy)
                        .accessibilityIdentifier("import.cancel")
                }
            }
            .padding(.top, 4)
        }
    }

    private var title: String {
        switch analysis.kind {
        case .markdown: return "Confirm Import"
        case .claude: return "Confirm Claude Import"
        case .chatgpt: return "Confirm ChatGPT Import"
        case .twitter, .communityArchive: return "Confirm Twitter Import"
        }
    }

    private var progressLabel: String {
        guard let progress = model.progress, progress.total > 0 else { return "Importing…" }
        switch analysis.kind {
        case .twitter, .communityArchive:
            return "Importing… \(progress.done) / \(progress.total)"
        case .claude, .chatgpt:
            return "Importing… \(jsLocaleNumber(progress.done)) of \(jsLocaleNumber(progress.total)) messages"
        case .markdown:
            return "Importing…"
        }
    }

    @ViewBuilder private var summary: some View {
        VStack(alignment: .leading, spacing: 6) {
            switch analysis.kind {
            case .markdown:
                if !model.singleDocument {
                    line(Text("Found ") + bold(analysis.totalFiles)
                         + Text(" document\(analysis.totalFiles == 1 ? "" : "s") (\(jsLocaleNumber(analysis.totalSize)) bytes)"))
                }
                line(Text("Estimated tokens: ") + bold(analysis.totalTokens))
                if !analysis.errorLines.isEmpty {
                    line(Text("These files could not be imported and are left out:"))
                    ForEach(analysis.errorLines, id: \.self) { line(Text("•  \($0)")) }
                }
            case .claude, .chatgpt:
                line(Text("Found ") + bold(analysis.totalConversations) + Text(" conversation(s) with ")
                     + bold(analysis.totalMessages) + Text(" messages"))
                line(Text("Estimated tokens: ") + bold(analysis.totalTokens))
                line(Text("Each conversation will be imported as a separate thread."))
                ForEach(analysis.notices, id: \.self) { line(Text($0)) }
            case .twitter, .communityArchive:
                if analysis.kind == .communityArchive {
                    // Own tweets from the Community Archive (A.184): whose and how
                    // far the read went, how many are new, what happens to those
                    // already in Loore, and what the read did not cover.
                    line(Text(analysis.readLine))
                        .accessibilityIdentifier("import.ownTweetsRead")
                    line(Text(analysis.newLine))
                        .accessibilityIdentifier("import.ownTweetsNew")
                    if let inLoore = analysis.inLooreLine {
                        line(Text(inLoore)).accessibilityIdentifier("import.ownTweetsInLoore")
                    }
                    if let withheld = analysis.withheldLine {
                        line(Text(withheld)).accessibilityIdentifier("import.ownTweetsWithheld")
                    }
                    if let replies = analysis.repliesLine {
                        line(Text(replies)).accessibilityIdentifier("import.ownTweetsReplies")
                    }
                    if analysis.capped {
                        line(Text(analysis.capLine))
                            .accessibilityIdentifier("import.ownTweetsCapped")
                    }
                } else {
                    line(Text("Found ") + bold(analysis.totalTweets)
                         + Text(" tweets (\(analysis.originalCount) original, \(analysis.replyCount) replies)"))
                }
                if analysis.skippedRetweets > 0 {
                    line(Text("Skipped \(analysis.skippedRetweets) retweets"))
                }
                let withReplies = model.repliesIncluded(analysis.kind)
                line(Text("Estimated tokens: ")
                     + bold(withReplies ? analysis.totalTokens : analysis.originalTokens)
                     + Text(" (\(withReplies ? analysis.totalTweets : analysis.originalCount) tweets)"))
            }
        }
        .accessibilityElement(children: .contain)
            .accessibilityIdentifier("import.summary")
    }

    private func bold(_ n: Int) -> Text {
        Text(jsLocaleNumber(n)).font(LooreFont.sans(14.4, .medium)).foregroundColor(LooreColor.textPrimary)
    }

    private func line(_ text: Text) -> some View {
        text
            .font(LooreFont.sans(14.4, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func radioGroup(_ label: String, selection: Binding<String>, options: [(String, String)]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            FieldLabel(text: label)
            ForEach(options, id: \.0) { value, title in
                Button { selection.wrappedValue = value } label: {
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: selection.wrappedValue == value ? "largecircle.fill.circle" : "circle")
                            .foregroundStyle(selection.wrappedValue == value ? LooreColor.accent : LooreColor.textMuted)
                            .accessibilityHidden(true)
                        Text(title)
                            .foregroundStyle(LooreColor.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .font(LooreFont.sans(14.4, .light))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(model.busy)
                .accessibilityAddTraits(selection.wrappedValue == value ? .isSelected : [])
            }
        }
    }
}

/// "Previously Deleted Content" (409 `deleted_content_matches`).
private struct DeletedContentDialog: View {
    let count: Int
    let onChoice: (String?) -> Void

    var body: some View {
        let many = count != 1
        LooreDialogCard {
            ImportDialogTitle(text: "Previously Deleted Content")
            (Text("\(count)").font(LooreFont.sans(14.7, .medium)).foregroundColor(LooreColor.textPrimary)
             + Text(" message\(many ? "s" : "") in this import \(many ? "match" : "matches") content you previously deleted. Restore \(many ? "them" : "it"), or keep \(many ? "them" : "it") deleted?"))
                .font(LooreFont.body)
                .foregroundStyle(LooreColor.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 8) {
                Button("Restore deleted content") { onChoice("restore") }.buttonStyle(.loorePrimary)
                Button("Keep it deleted") { onChoice("skip") }.buttonStyle(.looreOutline)
                Button("Cancel import") { onChoice(nil) }.buttonStyle(.looreQuiet)
            }
        }
    }
}

/// "Import Finished" with the big serif numbers and the notes, and the
/// rebuild question when the server asks it (#625).
private struct ImportFinishedDialog: View {
    let result: ImportResult
    var rebuildAnswer: ImportModel.RebuildAnswer?
    var onRebuild: (Bool) -> Void = { _ in }
    /// One file's import: "Open the entry" (web: the result's link to it).
    var onOpenEntry: (Int) -> Void = { _ in }
    let onOK: () -> Void

    var body: some View {
        LooreDialogCard {
            ImportDialogTitle(text: "Import Finished")
            HStack(spacing: 28) {
                ForEach(result.stats, id: \.label) { stat in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(jsLocaleNumber(stat.value))
                            .font(LooreFont.serif(35.2, .light, relativeTo: .largeTitle))
                            .foregroundStyle(stat.highlight ? LooreColor.accent : LooreColor.textPrimary)
                        Text(stat.label.uppercased())
                            .font(LooreFont.sans(11.2, .regular))
                            .tracking(1.1)
                            .foregroundStyle(LooreColor.textMuted)
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("import.finished")
            ForEach(result.notes, id: \.self) { note in
                Text(note)
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let question = result.rebuildQuestion {
                rebuildQuestion(question)
            }
            HStack(spacing: 10) {
                if let entryId = result.entryId {
                    Button("Open the entry") { onOpenEntry(entryId) }
                        .buttonStyle(.loorePrimary)
                        .accessibilityIdentifier("import.openEntry")
                    Button("OK", action: onOK)
                        .buttonStyle(.looreOutline)
                        .accessibilityIdentifier("import.ok")
                } else {
                    Button("OK", action: onOK)
                        .buttonStyle(.loorePrimary)
                        .accessibilityIdentifier("import.ok")
                }
            }
        }
    }

    /// Two equal answers, nothing preselected (as the web's question).
    @ViewBuilder
    private func rebuildQuestion(_ question: ProfileRebuildQuestion) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Rectangle().fill(LooreColor.border).frame(height: 1)
            Text(ProfileRebuildQuestion.title)
                .font(LooreFont.serif(19, .light, relativeTo: .title3))
                .foregroundStyle(LooreColor.textPrimary)
            switch rebuildAnswer {
            case .rebuilding:
                status(question.savedYes)
            case .kept:
                status(ProfileRebuildQuestion.savedNo)
            case .skipped(let message):
                status(message)
            default:
                ForEach(question.lines, id: \.self) { line in
                    Text(line)
                        .font(LooreFont.sans(14.4, .light))
                        .foregroundStyle(LooreColor.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                let sending = rebuildAnswer == .sending
                VStack(alignment: .leading, spacing: 8) {
                    Button(sending ? "Starting…" : ProfileRebuildQuestion.yes) { onRebuild(true) }
                        .buttonStyle(.looreOutline)
                        .accessibilityIdentifier("import.rebuildYes")
                    Button(ProfileRebuildQuestion.no) { onRebuild(false) }
                        .buttonStyle(.looreOutline)
                        .accessibilityIdentifier("import.rebuildNo")
                }
                .disabled(sending)
                if case .failed(let message) = rebuildAnswer {
                    Text(message)
                        .font(LooreFont.sans(13.6, .light))
                        .foregroundStyle(LooreColor.accent)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("import.rebuildQuestion")
    }

    private func status(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.sans(14.4, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .fixedSize(horizontal: false, vertical: true)
    }
}
