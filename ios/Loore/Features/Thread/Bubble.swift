import SwiftUI

/// The collapsed card text rules of the web's `Bubble` (`splitPreview` and
/// the thread-name rule), pinned by `Bubble.test.js`.
enum BubblePreview {
    struct Split: Equatable {
        var title: String
        var body: String
        var isHeading: Bool
    }

    /// First line (a leading `# ` stripped) and the rest, trimmed.
    static func split(_ text: String?) -> Split {
        let raw = text ?? ""
        let isHeading = JSRegex.test(raw, #"^#\s+"#)
        let display = JSRegex.replaceFirst(raw, #"^#\s+"#, "")
        let newline = display.jsIndexOf("\n")
        return Split(
            title: newline > 0 ? display.jsSubstring(0, newline) : display,
            body: newline > 0 ? display.jsSubstring(newline + 1).jsTrimmed : "",
            isHeading: isHeading)
    }

    /// Title and body a card shows. A thread name replaces the title; the
    /// entry's first line is dropped only when it was a heading.
    static func display(text: String?, threadName: String?) -> (heading: String, body: String) {
        let parts = split(text)
        let name = (threadName ?? "").jsTrimmed
        let heading = name.isEmpty ? parts.title : name
        let body = !name.isEmpty && !parts.isHeading ? (text ?? "").jsTrimmed : parts.body
        return (heading, withoutMarks(body))
    }

    /// The two lines under a card's title are plain text: without the marks of
    /// headings, quotes and bold, also of a bold that the preview cuts off (web
    /// `withoutMarks`). Code stays as it is written: a # or ** there is no mark.
    static func withoutMarks(_ text: String) -> String {
        var s = JSRegex.replaceAll(text, code + #"|^ {0,3}(?:#{1,6}[ \t]+|>[ \t]?)+"#, "$1", options: .anchorsMatchLines)
        s = JSRegex.replaceAll(s, code + #"|\*\*(\S(?:[^*]*\S)?)\*\*"#, "$1$3", options: .anchorsMatchLines)
        return JSRegex.replaceAll(s, code + #"|(^|\s)\*\*(?=\S)"#, "$1$3", options: .anchorsMatchLines)
    }

    /// A fenced block or a piece in backticks, closed or cut off by the end of
    /// the text; the same as the web's `CODE`.
    private static let code = #"(^[ \t]*(?:>[ \t]?)*(```|~~~)[^`\n]*(?:\n[\s\S]*?)?"#
        + #"(?:\n[ \t]*(?:>[ \t]?)*\2[^\n]*|(?![\s\S]))"#
        + #"|`+[^`\n]*(?:`+|(?![\s\S])))"#

    /// A reply's quote markers (`{quote:12}`, `{quote_ext:34}`) become cards on
    /// the node's own page; in a card they would read as raw markup, so they are
    /// left out (web `stripQuoteMarkers`; every earlier gleaning above a "Glean
    /// again" is full of them, #435).
    static func stripQuoteMarkers(_ text: String) -> String {
        var s = JSRegex.replaceAll(text, #"[ \t]*\{quote(?:_ext)?:\d+\}[ \t]*"#, " ")
        s = JSRegex.replaceAll(s, #" +\n"#, "\n")
        s = JSRegex.replaceAll(s, #"\n{3,}"#, "\n\n")
        return s.jsTrimmed
    }

    /// Whether the collapsed card hides something (title > 120, body > 250, > 2 lines).
    static func canExpand(content: String?, text: String?) -> Bool {
        guard content != nil else { return false }
        let parts = split(text)
        return parts.title.jsLength > 120 || parts.body.jsLength > 250 || parts.body.jsLines.count > 2
    }

    /// Prompt tags: both read prompts are "Glean" (#435, Peter's name for the
    /// read); other keys capitalised, `_` → space.
    static func promptLabel(_ key: String, severalSources: Bool = false) -> String {
        // A glean's prompt: "Glean", or with its source for News and World risks
        // (NEWS_GLEAN_V1), never the prompt's own "Read news" (users know it as Glean).
        if let tag = GleanSources.promptTag(key, several: severalSources) { return tag }
        guard let first = key.first else { return key }
        return (String(first).uppercased() + key.dropFirst()).replacingOccurrences(of: "_", with: " ")
    }
}

/// What a card shows, from any of the node shapes (ancestor, child, Log card).
struct BubbleData: Identifiable, Equatable {
    var id: Int
    var content: String?
    /// An answer that was spoken over: the card shows what was said; opened, the rest too.
    var interrupted: InterruptedAnswer?
    var preview: String?
    var threadName: String?
    var deleted = false
    var inaccessible = false
    var username: String = ""
    var llmModel: String?
    /// "<model name> via @<requester>" on an AI reply in a shared thread.
    var llmLabel: String?
    /// A message Loore prepared: labelled "Loore" (`by_loore`).
    var byLoore = false
    var humanOwnerUsername: String?
    var origin: String?
    var createdAt: Date?
    var childCount = 0
    var pinned = false
    var promptKey: String?
    var hasOriginalAudio = false
    var isPublic = false
    /// "No other user sees this reply" under the footer (the owner's private AI reply
    /// under a node others can read).
    var privateReplyNote = false

    var text: String? {
        let plain = (content == nil ? preview : interrupted?.saidOnly ?? content).map(BubblePreview.stripQuoteMarkers)
        // The heading over an errand's offer is left out, its sentence stays (A.240).
        return llmModel == nil ? plain : plain.map(ErrandText.cardText)
    }
    var canExpand: Bool {
        !isPlaceholder && content != nil
            && (interrupted != nil || BubblePreview.canExpand(content: content, text: text))
    }
    var isPlaceholder: Bool { deleted || inaccessible }
}

extension BubbleData {
    init(_ n: AncestorNode) {
        self.init(id: n.id, content: n.content, interrupted: n.interrupted, preview: n.preview, deleted: n.deleted,
                  username: n.username ?? "", llmModel: n.llmModel, llmLabel: n.llmLabel, byLoore: n.byLoore,
                  humanOwnerUsername: n.humanOwnerUsername, createdAt: n.createdAt,
                  childCount: n.childCount, promptKey: n.systemPrompt.promptKey,
                  isPublic: n.privacyLevel == .public)
    }

    init(_ n: TreeNode) {
        self.init(id: n.id, content: n.content, interrupted: n.interrupted, deleted: n.deleted,
                  inaccessible: n.inaccessible,
                  username: n.username ?? "", llmModel: n.llmModel, llmLabel: n.llmLabel, byLoore: n.byLoore,
                  humanOwnerUsername: n.humanOwnerUsername, origin: n.origin, createdAt: n.createdAt,
                  childCount: n.childCount, promptKey: n.systemPrompt.promptKey,
                  isPublic: n.privacyLevel == .public)
    }

    init(_ card: LogCard) {
        self.init(id: card.id, preview: card.preview, threadName: card.threadName, username: card.username,
                  llmModel: card.llmModel, llmLabel: card.llmLabel, byLoore: card.byLoore,
                  humanOwnerUsername: card.humanOwnerUsername, origin: card.origin,
                  createdAt: card.createdAt, childCount: card.childCount, pinned: card.pinnedAt != nil,
                  promptKey: card.promptKey, hasOriginalAudio: card.hasOriginalAudio)
    }
}

/// One kebab menu entry (web `buildActions`).
struct BubbleAction: Identifiable {
    enum Kind { case reply, other }
    var id: String { label }
    var label: String
    var kind: Kind = .other
    var destructive = false
    /// A second, muted line under the label (a submenu item's).
    var subtitle: String?
    /// Marked with a check: the chosen one among a submenu's items.
    var checked = false
    /// A submenu: these entries open from this one, which has no action of its own
    /// ("Glean for this reflection" with one entry per source, NEWS_GLEAN_V1).
    var children: [BubbleAction] = []
    var action: () -> Void = {}
}

/// Non-focal card (web `Bubble`): ancestors, children, Log cards.
struct BubbleView: View {
    let data: BubbleData
    var actions: [BubbleAction] = []
    /// A caller's tag shown before the built-in ones (web `tag` prop; References).
    var tag: String?
    /// Replaces `NodeFooter` (web `footer` prop; References pass `ReferenceFooter`).
    var footerOverride: AnyView?
    var onOpen: (() -> Void)?
    /// Optional: cards are also drawn where no app state is set (tests, previews).
    @Environment(AppState.self) private var app: AppState?
    @State private var expanded = false

    var body: some View {
        HStack(alignment: .center, spacing: 4) {
            card
            if !data.isPlaceholder && !actions.isEmpty {
                KebabMenu(actions: actions)
            } else {
                Color.clear.frame(width: KebabMenu.width)
            }
        }
    }

    private var card: some View {
        let preview = BubblePreview.display(text: data.text, threadName: data.threadName)
        let heading = preview.heading.jsLength > 120 ? preview.heading.jsPrefix(120) + "..." : preview.heading
        let body = preview.body.jsLength > 250 ? preview.body.jsPrefix(250) + "..." : preview.body
        return VStack(alignment: .leading, spacing: 0) {
            if data.deleted {
                placeholderLine("[Node deleted]")
            } else if data.inaccessible {
                placeholderLine("[Node inaccessible]")
            } else if expanded, let parts = data.interrupted {
                InterruptedAnswerView(parts: parts, style: .bubble) { part, style in
                    MarkdownView(markdown: BubblePreview.stripQuoteMarkers(part), style: style)
                        .readingTextTap(onOpen)
                }
                .padding(.bottom, 9.6)
            } else if expanded, let content = data.content {
                MarkdownView(markdown: BubblePreview.stripQuoteMarkers(content), style: .bubble)
                    .readingTextTap(onOpen)
                    .padding(.bottom, 9.6)
            } else {
                Text(heading)
                    .font(LooreFont.sans(16, .regular))
                    .foregroundStyle(LooreColor.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, body.isEmpty ? 0 : 9.6)
                if !body.isEmpty {
                    // The web's collapsed body is `white-space: normal`: runs of
                    // whitespace, newlines included, show as one space.
                    Text(JSRegex.replaceAll(body, #"\s+"#, " "))
                        .font(LooreFont.sans(14.7, .light))
                        .foregroundStyle(LooreColor.textSecondary)
                        .lineSpacing(6)
                        .lineLimit(2)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            if !data.inaccessible {
                footerRow
            }
            if data.privateReplyNote && !data.isPlaceholder {
                PrivateReplyNote()
            }
        }
        .padding(.vertical, LooreSpacing.cardVertical)
        .padding(.horizontal, LooreSpacing.cardHorizontal)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.card))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.card).strokeBorder(LooreColor.border))
        .contentShape(RoundedRectangle(cornerRadius: LooreRadius.card))
        .onTapGesture {
            guard !data.isPlaceholder else { return }
            onOpen?()
        }
        .accessibilityElement(children: .contain)
        .accessibilityAddTraits(data.isPlaceholder ? [] : .isButton)
    }

    private func placeholderLine(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.sansOblique(15.2, .regular))
            .foregroundStyle(LooreColor.textMuted)
            .padding(.bottom, 9.6)
    }

    @ViewBuilder private var footer: some View {
        if let footerOverride {
            footerOverride
        } else {
            nodeFooter
        }
    }

    private var nodeFooter: some View {
        NodeFooterView(
            username: data.username, createdAt: data.createdAt, childCount: data.childCount,
            humanOwnerUsername: data.humanOwnerUsername, llmModel: data.llmModel, llmLabel: data.llmLabel,
            byLoore: data.byLoore, origin: data.origin, isPublic: data.isPublic,
            onReply: data.isPlaceholder ? nil : actions.first(where: { $0.kind == .reply })?.action)
    }

    /// Footer left, tags right; on a narrow card the tags drop below.
    private var footerRow: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .center, spacing: 8) {
                footer.fixedSize()
                Spacer(minLength: 0)
                tags.fixedSize()
            }
            VStack(alignment: .leading, spacing: 0) {
                footer
                HStack {
                    Spacer(minLength: 0)
                    tags
                }
            }
        }
    }

    @ViewBuilder private var tags: some View {
        if !data.isPlaceholder {
            HStack(spacing: 6) {
                if let tag { LooreTag(text: tag) }
                if data.pinned { LooreTag(text: "Pinned") }
                if let key = data.promptKey {
                    LooreTag(text: BubblePreview.promptLabel(
                        key, severalSources: (app?.capabilities.gleanSources.count ?? 0) > 1))
                } else if data.hasOriginalAudio {
                    LooreTag(text: "Voice Note")
                }
                if data.canExpand {
                    Button {
                        withAnimation(LooreMotion.quick) { expanded.toggle() }
                    } label: {
                        Image(systemName: expanded ? "chevron.up" : "chevron.down")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(LooreColor.textMuted)
                            .frame(width: 32, height: 28)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(expanded ? "Collapse preview" : "Expand preview")
                }
            }
            .padding(.top, 12)
        }
    }
}

/// A lock and "No other user sees this reply": a private AI reply under a node others
/// can read, shown to its owner only (2026-11-12). Footer type, muted; the lock
/// of the Private privacy option, drawn as the footer's outline symbols are.
struct PrivateReplyNote: View {
    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: "lock")
                .font(.system(size: 10.5, weight: .regular))
                .accessibilityHidden(true)
            Text(SharedThread.privateReplyNote)
        }
        .font(LooreFont.meta)
        .foregroundStyle(LooreColor.textMuted)
        .padding(.top, 8)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("thread.privateReplyNote")
    }
}

/// The ⋮ button beside a card (always visible on touch, as the web does on
/// `hover: none` devices).
struct KebabMenu: View {
    static let width: CGFloat = 26
    let actions: [BubbleAction]

    var body: some View {
        Menu {
            ForEach(actions) { item in
                if item.children.isEmpty {
                    Self.button(item)
                } else {
                    Menu(item.label) {
                        ForEach(item.children) { Self.button($0) }
                    }
                }
            }
        } label: {
            Image(systemName: "ellipsis")
                .rotationEffect(.degrees(90))
                .font(.system(size: 14, weight: .bold))
                .foregroundStyle(LooreColor.textMuted)
                .frame(width: Self.width, height: 44)
                .contentShape(Rectangle())
        }
        .accessibilityLabel("More actions")
    }

    /// A menu entry: its label, a muted second line when it has one (the menu's
    /// subtitle), and a check on the chosen one.
    @ViewBuilder
    static func button(_ item: BubbleAction) -> some View {
        Button(role: item.destructive ? .destructive : nil, action: item.action) {
            if item.checked {
                Label {
                    Text(item.label)
                    if let subtitle = item.subtitle { Text(subtitle) }
                } icon: {
                    Image(systemName: "checkmark")
                }
            } else {
                Text(item.label)
                if let subtitle = item.subtitle { Text(subtitle) }
            }
        }
        .accessibilityAddTraits(item.checked ? .isSelected : [])
    }
}

/// Author · via origin · date · replies (web `NodeFooter`), plus trailing extras.
struct NodeFooterView<Extras: View>: View {
    let username: String
    let createdAt: Date?
    let childCount: Int
    var humanOwnerUsername: String?
    var llmModel: String?
    /// The server's label for an AI reply in a shared thread; replaces the model id.
    var llmLabel: String?
    /// A message Loore prepared (web `NodeFooter`'s `byLoore`): "Loore", not
    /// its stored model.
    var byLoore = false
    var origin: String?
    var isPublic = false
    var onReply: (() -> Void)?
    @ViewBuilder var extras: () -> Extras

    @Environment(AppState.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        Group {
            if stacked {
                // One row cannot hold author, date and the icons at these sizes,
                // nor the label of an AI reply in a shared thread ("<model> via
                // @<name>", which must be read in full): author (and origin) on
                // top, the rest wrapping below.
                VStack(alignment: .leading, spacing: 4) {
                    author
                    if let origin, !origin.isEmpty { originText(origin) }
                    FlowLayout(spacing: 10, lineSpacing: 4) {
                        Text(LooreDateFormat.dateTime(createdAt))
                        reply
                        if Extras.self != EmptyView.self { extras() }
                    }
                }
            } else {
                HStack(spacing: 6) {
                    author
                    if let origin, !origin.isEmpty {
                        dot
                        originText(origin)
                    }
                    dot
                    Text(LooreDateFormat.dateTime(createdAt)).lineLimit(1).fixedSize()
                    dot
                    reply
                    if Extras.self != EmptyView.self {
                        dot
                        HStack(spacing: 10) { extras() }
                    }
                }
            }
        }
        .font(LooreFont.meta)
        .foregroundStyle(LooreColor.textMuted)
        .padding(.top, 12)
    }

    /// Author on its own line: at accessibility sizes, and for a labelled AI reply.
    private var stacked: Bool {
        typeSize.isAccessibilitySize || !(llmLabel ?? "").isEmpty
    }

    @ViewBuilder private var author: some View {
        let name = Text(displayName).lineLimit(stacked ? 2 : 1)
        if NodeFooterText.linksToAuthor(username: username, byLoore: byLoore, humanOwnerUsername: humanOwnerUsername) {
            Button(action: openAuthor) { name }
                .buttonStyle(.plain)
        } else {
            name
        }
    }

    private func originText(_ origin: String) -> some View {
        Text("via \(origin)").lineLimit(1)
            .accessibilityLabel("Imported from \(origin)")
    }

    @ViewBuilder private var reply: some View {
        if let onReply {
            Button(action: onReply) { replyIcon }
                .buttonStyle(.plain)
                .accessibilityLabel("Reply")
        } else {
            replyIcon
        }
    }

    private var dot: some View {
        Text("·").foregroundStyle(LooreColor.border).accessibilityHidden(true)
    }

    private var replyIcon: some View {
        HStack(spacing: 4) {
            Image(systemName: "ellipsis.bubble")
                .font(.system(size: 12, weight: .regular))
            if childCount > 0 { Text("\(childCount)") }
        }
        .frame(minHeight: 28)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        .accessibilityLabel(childCount == 1 ? "1 reply" : "\(childCount) replies")
    }

    /// The author's name as the footer shows it (`NodeFooterText.author`).
    var displayName: String {
        NodeFooterText.author(username: username, llmModel: llmModel, llmLabel: llmLabel, byLoore: byLoore,
                              humanOwnerUsername: humanOwnerUsername, isPublic: isPublic)
    }

    private func openAuthor() {
        let who = (humanOwnerUsername?.isEmpty == false ? humanOwnerUsername : nil) ?? username
        if isPublic || app.user?.username != who {
            app.open(.webPage(path: "/@\(who)"))
        } else {
            app.open(.profile)
        }
    }
}

extension NodeFooterView where Extras == EmptyView {
    init(username: String, createdAt: Date?, childCount: Int, humanOwnerUsername: String? = nil,
         llmModel: String? = nil, llmLabel: String? = nil, byLoore: Bool = false, origin: String? = nil,
         isPublic: Bool = false, onReply: (() -> Void)? = nil) {
        self.init(username: username, createdAt: createdAt, childCount: childCount,
                  humanOwnerUsername: humanOwnerUsername, llmModel: llmModel, llmLabel: llmLabel, byLoore: byLoore,
                  origin: origin,
                  isPublic: isPublic, onReply: onReply, extras: { EmptyView() })
    }
}

/// The footer's author text, apart from the view so it can be tested.
enum NodeFooterText {
    /// The entry Loore opened a thread of two with belongs to no person: a
    /// name, and nobody's page to go to.
    static func linksToAuthor(username: String, byLoore: Bool, humanOwnerUsername: String?) -> Bool {
        guard byLoore else { return true }
        guard let human = humanOwnerUsername, !human.isEmpty else { return false }
        return human != username
    }

    /// The author's name; for an AI reply the server's label when it sends one
    /// (a shared thread: "<model name> via @<requester>"), else the model id,
    /// with "· via human" on public nodes. A message Loore prepared (`by_loore`)
    /// was written by no model: it is "Loore".
    static func author(username: String, llmModel: String?, llmLabel: String?, byLoore: Bool = false,
                       humanOwnerUsername: String?, isPublic: Bool) -> String {
        if !byLoore, let llmLabel, !llmLabel.isEmpty { return llmLabel }
        if let shown = byLoore ? "Loore" : llmModel, !shown.isEmpty {
            if isPublic, let human = humanOwnerUsername, !human.isEmpty { return "\(shown) · via \(human)" }
            return shown
        }
        return username
    }
}
