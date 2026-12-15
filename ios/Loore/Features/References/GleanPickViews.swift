import SwiftUI

/// What Loore read of a glean's pick of an article (NEWS_GLEAN_V1; web
/// `LooreReadLine`), above the text on its card and on its reference page:
/// "What Loore read · 4,812 characters", "What Loore read · the outlet's
/// description only: <why>.", or for a World risks item "Summary by Sentinel ·
/// via Sentinel", the last words linked to Sentinel's site. Nothing for a mode the
/// app does not know.
struct LooreReadLine: View {
    let info: LooreRead
    @Environment(AppState.self) private var app

    var body: some View {
        if let label = info.label {
            Group {
                if let site = info.siteURL {
                    Text("\(label) · ") + Text(WorldRisksWindowLine.link("via Sentinel", to: site)).underline()
                } else {
                    Text(label)
                }
            }
            .font(LooreFont.sans(12.5, .light))
            .foregroundStyle(LooreColor.textMuted)
            .tint(LooreColor.textMuted)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .environment(\.openURL, OpenURLAction { url in
                app.open(.external(url))
                return .handled
            })
            .accessibilityIdentifier("pick.looreRead")
        }
    }
}

/// The bookmark on a glean's pick card (web `PickSaveBookmark`), for the pick's
/// owner only (the card decides). A tap saves the pick to the references in place
/// (`POST /api/external/items/<id>/save`): a tweet as a bookmark, an article as a
/// saved page, its marks and the pick's record kept. The filled bookmark takes it
/// back out (`DELETE`), to the pick it was. The glyph shows the state the server
/// confirmed; a tap while one is saving is ignored.
struct PickSaveBookmark: View {
    let itemId: Int
    let saved: Bool
    var size: CGFloat = 16
    var onChange: ((Bool) -> Void)?

    static let saveLabel = "Save to references"
    static let savedLabel = "Saved to references"
    static let failureText = "Could not update your references."

    @Environment(AppState.self) private var app
    @State private var isSaved = false
    @State private var busy = false

    var body: some View {
        Button(action: toggle) {
            Image(systemName: isSaved ? "bookmark.fill" : "bookmark")
                .font(.system(size: size, weight: .light))
                .foregroundStyle(isSaved ? LooreColor.accent : LooreColor.textMuted)
                .frame(width: 40, height: 40)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(busy)
        .help(isSaved ? Self.savedLabel : Self.saveLabel)
        .accessibilityLabel(isSaved ? Self.savedLabel : Self.saveLabel)
        .accessibilityHint(isSaved ? "Removes it from your references" : "")
        .accessibilityAddTraits(isSaved ? .isSelected : [])
        .accessibilityIdentifier("pick.save")
        .onAppear { isSaved = saved }
        .onChange(of: saved) { _, new in isSaved = new }
    }

    private func toggle() {
        guard !busy else { return }
        busy = true
        let want = !isSaved
        Task {
            defer { busy = false }
            do {
                let answer = try await Self.send(itemId: itemId, save: want, api: app.api)
                isSaved = answer.saved
                onChange?(answer.saved)
                app.signals.post(.referencesChanged)
            } catch {
                app.toasts.show((error as? APIError)?.userMessage(fallback: Self.failureText) ?? Self.failureText,
                                duration: 4)
            }
        }
    }

    /// `POST` saves, `DELETE` takes it back out; both answer `{saved, id, source}`.
    static func send(itemId: Int, save: Bool, api: APIClient) async throws -> PickSaveAnswer {
        let path = APIPath.externalItemSave(itemId)
        if save { return try await api.post(path) }
        return try await api.delete(path)
    }
}
