import SwiftUI

/// "Your tweets from the Community Archive" on Import (web `OwnTweetsCard`,
/// A.184): for an account whose X account Loore knows. It says what entries
/// mean against references and what the archive has against the X archive
/// file; "Fetch my tweets" reads them on the server (`ImportModel.fetchOwnTweets`)
/// and opens the X archive's confirm dialog.
struct OwnTweetsCard: View {
    @Bindable var model: ImportModel
    let handle: String
    @Environment(AppState.self) private var app

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(OwnTweetsText.title)
                .font(LooreFont.serif(19.2, .light, relativeTo: .title3))
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, 6)
            (Text(OwnTweetsText.explainedLead)
             // OwnTweetsText.explainedLink, as a link (a literal, so it is read as Markdown).
             + Text("[References page](loore-app://references)").foregroundColor(LooreColor.accent)
             + Text(OwnTweetsText.explainedTail))
                .modifier(OwnTweetsHelp())
                .environment(\.openURL, OpenURLAction { _ in
                    app.open(.references(anchor: "sources"))
                    return .handled
                })
                .accessibilityIdentifier("import.ownTweetsExplained")
            Text(OwnTweetsText.source(handle))
                .modifier(OwnTweetsHelp())
                .accessibilityIdentifier("import.ownTweetsSource")
            Button {
                Task { await model.fetchOwnTweets() }
            } label: {
                if model.fetchingOwnTweets {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.mini).tint(LooreColor.bgDeep)
                        Text(OwnTweetsText.reading
                             + (model.ownTweetsRead > 0 ? " \(jsLocaleNumber(model.ownTweetsRead))" : ""))
                    }
                } else {
                    Text(OwnTweetsText.button)
                }
            }
            .buttonStyle(.loorePrimary)
            .disabled(model.fetchingOwnTweets || model.busy)
            .accessibilityIdentifier("import.ownTweetsFetch")
            if let message = model.ownTweetsMessage {
                Text(message)
                    .font(LooreFont.sans(13.6, .light))
                    .foregroundStyle(LooreColor.accent)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 10)
                    .accessibilityIdentifier("import.ownTweetsMessage")
            }
        }
        .padding(.vertical, 20)
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.card))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.card).strokeBorder(LooreColor.border))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("import.ownTweets")
    }
}

private struct OwnTweetsHelp: ViewModifier {
    func body(content: Content) -> some View {
        content
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.textMuted)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.bottom, 12)
    }
}
