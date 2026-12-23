import SwiftUI

/// The person's two records, always in this order so the names keep their
/// places when moving between them (web `RecordsHeader.RECORDS`): the Log (what
/// they wrote) and References (what they saved from elsewhere).
enum RecordsPage: String, CaseIterable, Hashable, Sendable {
    case log, references

    var name: String {
        switch self {
        case .log: return "Log"
        case .references: return "References"
        }
    }

    /// The search button's label (web `search`).
    var searchLabel: String {
        switch self {
        case .log: return "Search your entries"
        case .references: return "Search your references"
        }
    }

    /// The plus's label (web `add`): Write new entry, or the sheet that saves a reference.
    var addLabel: String {
        switch self {
        case .log: return "Write new entry"
        case .references: return SaveReferenceSheet.title
        }
    }
}

/// The header of the Log and References (web `RecordsHeader`, Peter,
/// 2026-12-14: as on the web's Log page): both names side by side, the current
/// one as the page's heading with the accent rule under it the title's width,
/// the other a button that switches to it; on the right the search button and
/// the plus. One view, so the two headers cannot drift apart. When the row is
/// wider than the page (the largest text sizes on a 375 pt phone), the icons go
/// under the names, at the right, instead of pushing the page past its margins.
struct RecordsHeader: View {
    let current: RecordsPage
    let onSwitch: (RecordsPage) -> Void
    let onSearch: () -> Void
    let onAdd: () -> Void
    /// The plus's accessibility identifier (`log.writeNew`, `references.add`).
    let addIdentifier: String
    /// A small "?" beside the current page's title that opens a short text in a
    /// popover. Only References passes one ("What is a reference?", Peter,
    /// 2026-12-16); the Log's header has none and stays as it was.
    var titleInfo: TitleInfo? = nil

    /// The "?" button's label and identifier, whether its popover shows, and the
    /// popover's content.
    struct TitleInfo {
        let label: String
        let identifier: String
        let isPresented: Binding<Bool>
        let content: AnyView
    }

    @ScaledMetric(relativeTo: .title3) private var infoGlyph: CGFloat = 16

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .center, spacing: 16) {
                names
                Spacer(minLength: 0)
                icons
            }
            VStack(alignment: .leading, spacing: 8) {
                names
                HStack {
                    Spacer()
                    icons
                }
            }
        }
    }

    /// The web's gap between the names is 1.75rem.
    private var names: some View {
        HStack(alignment: .firstTextBaseline, spacing: 28) {
            ForEach(RecordsPage.allCases, id: \.self) { page in
                if page == current {
                    currentName(page)
                } else {
                    otherName(page)
                }
            }
        }
        .fixedSize()
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Your records")
    }

    @ViewBuilder private func currentName(_ page: RecordsPage) -> some View {
        if let titleInfo {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                currentTitle(page)
                infoButton(titleInfo)
            }
        } else {
            currentTitle(page)
        }
    }

    private func currentTitle(_ page: RecordsPage) -> some View {
        VStack(alignment: .leading, spacing: 12.8) {
            Text(page.name)
                .font(LooreFont.pageTitle)
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits([.isHeader, .isSelected])
            Rectangle()
                .fill(LooreColor.accent.opacity(0.5))
                .frame(height: 1)
                .accessibilityHidden(true)
        }
        .accessibilityIdentifier("records.current.\(page.rawValue)")
    }

    /// Opens on a tap (never on hover); a tap outside, or the escape gesture,
    /// closes it. A popover on the iPhone too: three sentences do not need a
    /// sheet. The rule under the title keeps the title's width.
    ///
    /// A plain question mark, no circle around it (Peter, 2026-12-17: "make
    /// the question mark icon subtler? No circle around it"), muted, and in
    /// the primary text colour while its popover shows (web `HelpPopover`).
    private func infoButton(_ info: TitleInfo) -> some View {
        Button { info.isPresented.wrappedValue = true } label: {
            // A Text, so the glyph sits on the title's baseline.
            // Smaller and lifted, as an upper index after the title
            // (Peter, 2026-12-18).
            Text(Image(systemName: "questionmark"))
                .font(.system(size: infoGlyph * 0.75, weight: .light))
                .baselineOffset(infoGlyph * 0.65)
                .foregroundStyle(info.isPresented.wrappedValue ? LooreColor.textPrimary : LooreColor.textMuted)
                .frame(minWidth: 44, minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        // Close to the title, a space's width after it as before (the plain
        // mark is narrower than the circle was); the tap area stays 44 pt.
        .padding(.leading, -14)
        .padding(.trailing, -10)
        .accessibilityLabel(info.label)
        .accessibilityIdentifier(info.identifier)
        .popover(isPresented: info.isPresented, attachmentAnchor: .rect(.bounds), arrowEdge: .top) {
            info.content
                .presentationCompactAdaptation(.popover)
                .presentationBackground(LooreColor.bgCard)
        }
    }

    private func otherName(_ page: RecordsPage) -> some View {
        Button { onSwitch(page) } label: {
            Text(page.name)
                .font(LooreFont.pageTitle)
                .foregroundStyle(LooreColor.textMuted)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("records.switch.\(page.rawValue)")
    }

    private var icons: some View {
        HStack(spacing: 0) {
            PageHeaderIconButton(systemName: "magnifyingglass", label: current.searchLabel, action: onSearch)
                .keyboardShortcut("k", modifiers: .command)
            PageHeaderIconButton(systemName: "plus", label: current.addLabel, color: LooreColor.accent, action: onAdd)
                .accessibilityIdentifier(addIdentifier)
        }
        .padding(-8)
    }
}

/// The Log tab's page: the Log, or References when the header switched to it
/// (`Router.records`). The switch happens in place, as the Artifacts tab
/// switches its documents; References opened from More or a link is pushed
/// there as before.
struct RecordsTabRoot: View {
    @Environment(AppState.self) private var app

    var body: some View {
        switch app.router.records {
        case .log:
            LogView()
        case .references:
            ReferencesView(inLogTab: true)
        }
    }
}
