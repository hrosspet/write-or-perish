import SwiftUI
import Observation

/// What a Community Archive read covered (web `ReadWindowLine`).
struct ReadWindowLine: View {
    let window: ReadWindow

    static func text(_ w: ReadWindow, timeZone: TimeZone = .current) -> String? {
        guard w.windowEnd != nil else { return nil }
        let from = LooreDateFormat.dateTime(w.windowStart, timeZone: timeZone)
        let to = LooreDateFormat.dateTime(w.windowEnd, timeZone: timeZone)
        var text = "Tweets from \(from) to \(to) (your time): \(enUS(w.tweets)) by \(enUS(w.accounts)) accounts."
        if let excluded = w.excluded, excluded > 0 {
            text += " \(enUS(excluded)) you had already read were left out."
        }
        if let note = staleExportNote(w, timeZone: timeZone) {
            text += " " + note
        }
        return text
    }

    /// Web `staleExportNote` (#688): the archive had nothing newer than the window's end
    /// when the read was made (`export_stale`, set by the server past 36 hours). The
    /// newest tweet is `newestAt`: a read of part of the day (#717) ends earlier.
    static func staleExportNote(_ w: ReadWindow, timeZone: TimeZone = .current) -> String? {
        guard w.exportStale == true, let end = w.newestAt ?? w.windowEnd else { return nil }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_GB")
        formatter.timeZone = timeZone
        formatter.dateFormat = "d MMMM"
        return "The newest tweets available are from \(formatter.string(from: end)); the archive's daily export has not updated since."
    }

    /// `Number(n || 0).toLocaleString('en-US')`.
    static func enUS(_ n: Int?) -> String { jsLocaleNumber(n ?? 0) }

    var body: some View {
        if let text = Self.text(window) {
            Text(text)
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textMuted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 10)
                .accessibilityIdentifier("thread.readWindow")
        }
    }
}

/// What a news glean's reply read (NEWS_GLEAN_V1; web `NewsWindowLine`): the
/// day's articles and, for a two-step glean, how many the first step kept and how
/// many were read in full. The server sends `news_window` to the reply's owner only.
struct NewsWindowLine: View {
    let window: NewsWindow

    static func text(_ w: NewsWindow) -> String? {
        guard let articles = w.articles, articles > 0 else { return nil }
        let n = ReadWindowLine.enUS
        var parts = ["\(n(articles)) articles of the last day."]
        if w.steps == 2 {
            let how = w.step1 == "score" ? "scored" : "shortlisted"
            parts.append("\(n(w.shortlisted)) kept after they were \(how);")
            parts.append("\(n(w.withText)) read in full, \(n(w.descriptionOnly)) from their description only.")
            if let cut = w.cut, cut > 0 { parts.append("\(n(cut)) left out for length (still to read next time).") }
            if let failed = w.failedBatches, failed > 0 { parts.append("\(n(failed)) scoring batches failed.") }
        }
        return parts.joined(separator: " ")
    }

    var body: some View {
        if let text = Self.text(window) {
            Text(text)
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textMuted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 10)
                .accessibilityIdentifier("thread.newsWindow")
        }
    }
}

/// What a World risks glean's reply read of the Sentinel monitor's digest
/// (NEWS_GLEAN_V1; web `WorldRisksWindowLine`), with the attribution: "via
/// Sentinel", linked to its site. Owner only, as the news line.
struct WorldRisksWindowLine: View {
    let window: NewsWindow
    @Environment(AppState.self) private var app

    static func text(_ w: NewsWindow) -> String? {
        guard let articles = w.articles, articles > 0 else { return nil }
        let n = ReadWindowLine.enUS
        let digest = (w.digestDate?.isEmpty ?? true) ? "" : " of the digest of \(w.digestDate ?? "")"
        var parts = ["\(n(articles)) items\(digest)."]
        if w.shortlisted != nil {
            parts.append("\(n(w.shortlisted)) kept after they were scored;")
            parts.append("\(n(w.sent)) read with Sentinel's summary.")
        }
        if let failed = w.failedBatches, failed > 0 { parts.append("\(n(failed)) scoring batches failed.") }
        return parts.joined(separator: " ")
    }

    /// "via Sentinel" (the server's `via`, else Sentinel).
    static func via(_ w: NewsWindow) -> String { "via \((w.via?.isEmpty ?? true) ? "Sentinel" : w.via ?? "")" }

    static func link(_ words: String, to url: URL) -> AttributedString {
        var text = AttributedString(words)
        text.link = url
        return text
    }

    var body: some View {
        if let text = Self.text(window) {
            let site = window.site.flatMap { $0.isEmpty ? nil : URL(string: $0) }
            Group {
                if let site {
                    // The attribution links to Sentinel's site, in the line's own colour.
                    Text("\(text) ") + Text(Self.link(Self.via(window), to: site)).underline()
                } else {
                    Text("\(text) \(Self.via(window))")
                }
            }
            .font(LooreFont.sans(12.8, .light))
            .foregroundStyle(LooreColor.textMuted)
            .tint(LooreColor.textMuted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.bottom, 10)
            .environment(\.openURL, OpenURLAction { url in
                app.open(.external(url))
                return .handled
            })
            .accessibilityIdentifier("thread.worldRisksWindow")
        }
    }
}

/// Why a read was cancelled, under its text ("This read was cancelled."), for the
/// reply's owner (web `ReadCancelledLine`). The server sends `llm_task_error` to the
/// owner only, so anyone else gets no line.
struct ReadCancelledLine: View {
    let reason: String?

    static func text(_ reason: String?) -> String? {
        guard let reason, !reason.jsTrimmed.isEmpty else { return nil }
        return reason
    }

    var body: some View {
        if let text = Self.text(reason) {
            Text(text)
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textMuted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 9.6)
                .accessibilityIdentifier("thread.readCancelled")
        }
    }
}

/// The read state of a read reply's picks under the card (web `ReadReplyTail`).
struct ReadReplyTail: View {
    let nodeId: Int
    let unread: Int
    let total: Int
    var loaded = true
    let onMarkedAll: ([Int: Date]) -> Void

    @Environment(AppState.self) private var app
    @State private var marking = false

    /// "n unread" / "u of n unread", or "All read."; nil while loading or empty.
    static func stateText(unread: Int, total: Int, loaded: Bool) -> String? {
        guard loaded, total > 0 else { return nil }
        if unread == 0 { return "All read." }
        return unread == total ? "\(total) unread" : "\(unread) of \(total) unread"
    }

    var body: some View {
        if let text = Self.stateText(unread: unread, total: total, loaded: loaded) {
            HStack(spacing: 10) {
                Text(text)
                if unread > 0 {
                    MarkAllReadButton(nodeId: nodeId, onMarkedAll: onMarkedAll)
                }
            }
            .font(LooreFont.sans(12.8, .light))
            .foregroundStyle(LooreColor.textMuted)
            .padding(.top, 12)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("thread.readTail")
        }
    }
}

/// `POST /api/nodes/<id>/feed-picks/read` → `{read_at: {item_id: iso}}`.
private struct MarkAllReadButton: View {
    let nodeId: Int
    let onMarkedAll: ([Int: Date]) -> Void
    @Environment(AppState.self) private var app
    @State private var marking = false

    var body: some View {
        Button("Mark all as read") {
            marking = true
            Task {
                defer { marking = false }
                do {
                    let answer: FeedPicksReadAnswer = try await app.api.post(APIPath.feedPicksRead(nodeId))
                    onMarkedAll(answer.readAt)
                } catch {
                    app.toasts.show("Could not mark the list as read.", duration: 4)
                }
            }
        }
        .buttonStyle(.plain)
        .font(LooreFont.sans(12.8, .regular))
        .foregroundStyle(LooreColor.accentDim)
        .disabled(marking)
    }
}

/// The picks of a legacy feed reply and their read/verdict state (web `FeedPicks`).
@MainActor
@Observable
final class FeedPicksModel {
    let nodeId: Int
    private(set) var picks: [FeedPicksAnswer.Pick]?
    private(set) var error: String?
    weak var app: AppState?

    init(nodeId: Int, app: AppState? = nil) {
        self.nodeId = nodeId
        self.app = app
    }

    var unread: Int { picks?.filter { $0.item.readAt == nil }.count ?? 0 }

    func load() async {
        guard picks == nil, let api = app?.api else { return }
        do {
            let answer: FeedPicksAnswer = try await api.get(APIPath.feedPicks(nodeId))
            picks = answer.picks
        } catch {
            self.error = "Could not load the picks."
        }
    }

    func patch(_ index: Int, _ change: (inout ExternalItem) -> Void) {
        guard var list = picks, list.indices.contains(index) else { return }
        change(&list[index].item)
        picks = list
    }

    /// A verdict marks the pick read and is no longer "from another reply".
    func feedbackChanged(_ index: Int, verdict: String?, readAt: Date?) {
        patch(index) {
            $0.feedback = verdict
            $0.feedbackShared = false
            if let readAt { $0.readAt = readAt }
        }
    }

    func readChanged(_ index: Int, readAt: Date?) {
        patch(index) { $0.readAt = readAt }
    }

    func markedAll(_ readAt: [Int: Date]) {
        guard var list = picks else { return }
        for i in list.indices { if let date = readAt[list[i].item.id] { list[i].item.readAt = date } }
        picks = list
    }

    /// "Open on X" logs the open and marks the pick read (`{node_id, via:'open'}`),
    /// also when it was read already.
    func openedOnX(_ index: Int) async {
        guard let app, let item = picks?[safe: index]?.item else { return }
        do {
            let answer: ReadMarkAnswer = try await app.api.post(
                APIPath.externalItemRead(item.id), json: ["node_id": .int(nodeId), "via": "open"])
            readChanged(index, readAt: answer.readAt)
        } catch {
            app.toasts.show("Could not update the read mark.", duration: 4)
        }
    }

    func setForTesting(_ picks: [FeedPicksAnswer.Pick]) { self.picks = picks }
}

extension Array {
    subscript(safe index: Int) -> Element? { indices.contains(index) ? self[index] : nil }
}

/// The tweets a legacy Community Archive feed reply named (web `FeedPicks`,
/// map E §4.5): relevance margin, handle, tweet text, the model's reason,
/// date, "Open on X" (marks it read), verdict and read toggle. Owner only.
struct FeedPicksView: View {
    let nodeId: Int

    @Environment(AppState.self) private var app
    @State private var model: FeedPicksModel?

    var body: some View {
        Group {
            if let model {
                if let error = model.error {
                    Text(error).font(LooreFont.sans(12.8, .light)).foregroundStyle(LooreColor.accent)
                } else if let picks = model.picks, !picks.isEmpty {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(picks.enumerated()), id: \.element.id) { index, pick in
                            row(pick, index: index, model: model)
                            HairlineDivider()
                        }
                        Group {
                            if model.unread > 0 {
                                MarkAllReadButton(nodeId: nodeId) { model.markedAll($0) }
                            } else {
                                Text("All read.")
                            }
                        }
                        .font(LooreFont.sans(12.8, .light))
                        .foregroundStyle(LooreColor.textMuted)
                        .padding(.top, 12)
                    }
                    .padding(.top, 12)
                    .accessibilityElement(children: .contain)
                    .accessibilityLabel("Tweets picked from the Community Archive")
                }
            }
        }
        .task {
            let created = model ?? FeedPicksModel(nodeId: nodeId, app: app)
            model = created
            await created.load()
        }
    }

    private func row(_ pick: FeedPicksAnswer.Pick, index: Int, model: FeedPicksModel) -> some View {
        let item = pick.item
        let read = item.readAt != nil
        return HStack(alignment: .top, spacing: 12) {
            VStack(spacing: 4) {
                if let relevance = pick.relevance {
                    Text("\(relevance)%").font(LooreFont.sans(11.2, .regular)).foregroundStyle(LooreColor.textMuted)
                }
                if pick.recommended {
                    Circle().fill(LooreColor.accent).frame(width: 7, height: 7)
                }
            }
            .frame(width: 38)
            .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Button("@\(item.authorHandle ?? "")") {
                        if let url = URL(string: "https://x.com/\(item.authorHandle ?? "")") { app.open(.external(url)) }
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(LooreColor.textSecondary)
                    if pick.recommended { Text("recommended").foregroundStyle(LooreColor.accent) }
                    if let by = pick.pickedBy { Text(by == "random" ? "random sample" : by) }
                }
                .font(LooreFont.sans(12.8, .regular))
                .foregroundStyle(LooreColor.textMuted)
                .accessibilityValue(pick.relevance.map { "relevance \($0) percent" } ?? "")
                MarkdownView(markdown: item.content ?? "", style: .quote)
                if let why = pick.why, !why.isEmpty {
                    Text(why)
                        .font(LooreFont.sansOblique(13.6, .light))
                        .foregroundStyle(LooreColor.textMuted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 10) {
                    if let posted = item.postedAt { Text(LooreDateFormat.date(posted, relative: false)) }
                    if let link = item.url, let url = URL(string: link) {
                        Button("Twitter ↗") {
                            app.open(.external(url))
                            Task { await model.openedOnX(index) }
                        }
                        .buttonStyle(.plain)
                        .foregroundStyle(LooreColor.accentDim)
                    }
                    Spacer(minLength: 0)
                    ReferenceFeedbackControl(itemId: item.id, feedback: item.feedback, nodeId: nodeId,
                                             shared: item.feedbackShared) { verdict, readAt in
                        model.feedbackChanged(index, verdict: verdict, readAt: readAt)
                    }
                    ReadToggleLink(itemId: item.id, nodeId: nodeId, readAt: item.readAt) { readAt in
                        model.readChanged(index, readAt: readAt)
                    }
                }
                .font(LooreFont.sans(12.5, .light))
                .foregroundStyle(LooreColor.textMuted)
            }
        }
        .padding(.vertical, 12)
        .opacity(read ? 0.55 : 1)
    }
}

/// "Mark as read" / "Mark as unread" for one reference (web `ReferenceReadToggle`).
struct ReadToggleLink: View {
    let itemId: Int
    var nodeId: Int?
    let readAt: Date?
    let onChange: (Date?) -> Void

    @Environment(AppState.self) private var app
    @State private var marking = false

    var body: some View {
        Button(readAt != nil ? "Mark as unread" : "Mark as read") {
            marking = true
            var body: [String: JSONValue] = [:]
            if let nodeId { body["node_id"] = .int(nodeId) }
            Task {
                defer { marking = false }
                do {
                    let path = APIPath.externalItemRead(itemId)
                    let answer: ReadMarkAnswer = readAt != nil
                        ? try await app.api.send(.json(.delete, path, .object(body)))
                        : try await app.api.post(path, json: .object(body))
                    onChange(answer.readAt)
                } catch {
                    app.toasts.show("Could not update the read mark.", duration: 4)
                }
            }
        }
        .buttonStyle(.plain)
        .font(LooreFont.sans(12.8, .regular))
        .foregroundStyle(readAt != nil ? LooreColor.textMuted : LooreColor.accentDim)
        .disabled(marking)
    }
}
