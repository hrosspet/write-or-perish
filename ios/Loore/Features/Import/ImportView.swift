import SwiftUI

/// Import (web `ImportPage` = intro + `ImportData inline`, map E §7): the
/// person's own writing only. What someone else wrote is saved on References
/// (`ReferenceSourcesSection`), which the intro links.
struct ImportView: View {
    @Environment(AppState.self) private var app

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                Text("Import Data")
                    .font(LooreFont.serif(22.4, .light, relativeTo: .title))
                    .foregroundStyle(LooreColor.textPrimary)
                    .accessibilityAddTraits(.isHeader)
                    .padding(.bottom, 12)
                intro
                    .padding(.bottom, 24)
                ImportDataSection()
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.top, 24)
            .padding(.bottom, 48)
            .looreReadableWidth(600)
        }
        .scrollDismissesKeyboard(.interactively)
        .loorePageBackground()
        .navigationBarTitleDisplayMode(.inline)
    }

    /// The web page's intro: what belongs here, and where someone else's writing goes.
    private var intro: some View {
        (Text("Bring in what you wrote elsewhere: notes, journals, documents you wrote, your tweets and your conversations with ChatGPT or Claude. Everything imported here becomes your entries, and Loore treats it as written by you (in imported conversations, the AI's replies stay AI replies). For things written by someone else, use ")
         + Text("[References](loore-app://references)").foregroundColor(LooreColor.accent)
         + Text("."))
            .font(LooreFont.sans(14, .light))
            .foregroundStyle(LooreColor.textMuted)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
            .environment(\.openURL, OpenURLAction { _ in
                app.open(.references(anchor: nil))
                return .handled
            })
            .accessibilityIdentifier("import.intro")
    }
}
