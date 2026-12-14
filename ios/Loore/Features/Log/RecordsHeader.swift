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

    private func currentName(_ page: RecordsPage) -> some View {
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
