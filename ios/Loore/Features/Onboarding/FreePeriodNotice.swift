import SwiftUI

/// The free days end soon (first letters, #849; web `FreePeriodNotice`): from
/// three days before the end (the server's `ending_soon`) one quiet line at
/// the top of each page, with the end date and a link to Account's
/// Subscription row. Dismissed, it stays away for that end date on this
/// phone. Never over a conversation (Voice, a thread), as on the web. No
/// price and no way to buy: the link opens Account, which shows the state.
enum FreePeriodNotice {
    /// The line, or nil when nothing shows: the period runs with a few days
    /// left, this end date's notice was not dismissed, and the page (`route`;
    /// nil for a tab's first page) is not a conversation.
    static func text(_ freePeriod: FreePeriodState?, dismissedFor: String?, route: AppRoute?,
                     timeZone: TimeZone = .current) -> String? {
        guard let freePeriod, freePeriod.state == "running", freePeriod.endingSoon else { return nil }
        if let token = dismissToken(freePeriod), token == dismissedFor { return nil }
        if isConversation(route) { return nil }
        return FreePeriodText.endingNotice(endsAt: freePeriod.endsAt, timeZone: timeZone)
    }

    /// What a dismissal stores: the end it was for (a later period's end shows again).
    static func dismissToken(_ freePeriod: FreePeriodState?) -> String? {
        guard let end = freePeriod?.endsAt else { return nil }
        return String(Int(end.timeIntervalSince1970))
    }

    /// The web's `isConversationPage`: Voice and a thread.
    static func isConversation(_ route: AppRoute?) -> Bool {
        switch route {
        case .voice?, .thread?: return true
        default: return false
        }
    }
}

/// The notice at the top of a page of a tab (`TabStack`): `route` is the
/// page's, nil for the tab's first page.
struct FreePeriodNoticeBar: View {
    let route: AppRoute?
    @Environment(AppState.self) private var app
    @AppStorage(DefaultsKey.freePeriodNoticeDismissed) private var dismissedFor = ""

    var body: some View {
        let freePeriod = app.user?.freePeriod
        if let text = FreePeriodNotice.text(freePeriod, dismissedFor: dismissedFor, route: route) {
            HStack(alignment: .firstTextBaseline, spacing: 14) {
                Text(text)
                    .font(LooreFont.sans(14, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                // The link and × keep their size; the sentence wraps beside them.
                Button(FreePeriodText.noticeLink) { app.open(.account(anchor: "subscription")) }
                    .buttonStyle(.plain)
                    .font(LooreFont.sans(14, .light))
                    .foregroundStyle(LooreColor.accent)
                    .fixedSize()
                    .accessibilityIdentifier("freePeriod.notice.subscription")
                Button {
                    dismissedFor = FreePeriodNotice.dismissToken(freePeriod) ?? ""
                } label: {
                    Text("×")
                        .font(LooreFont.sans(18, .light))
                        .foregroundStyle(LooreColor.textMuted)
                        .frame(minWidth: 32, minHeight: 32)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .fixedSize()
                .accessibilityLabel("Dismiss")
                .accessibilityIdentifier("freePeriod.notice.dismiss")
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.vertical, 4)
            .background(LooreColor.bgSurface)
            .overlay(alignment: .bottom) {
                Rectangle().fill(LooreColor.border).frame(height: 1)
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("freePeriod.notice")
        }
    }
}
