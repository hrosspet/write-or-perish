import SwiftUI

/// The free days end soon (first letters, #849; web `FreePeriodNotice`): from
/// three days before the end (the server's `ending_soon`) one quiet line at
/// the top of each page, with the end date and a link to Account's
/// Subscription row. Dismissed, it stays away for that end date on this
/// phone. Never over a conversation (Voice, a thread), as on the web. No
/// price and no way to buy: the link opens Account, which shows the state.
///
/// Before the payment provider is live (the server's `payments_open` false):
/// the line says that subscriptions are not open yet and that Loore stays
/// open, in the last three days and after the end (`kept_open`), without the
/// link, as on the web.
enum FreePeriodNotice {
    /// The line, or nil when nothing shows: the period runs with a few days
    /// left (or, while no payment can be taken, ended and kept open), this end
    /// date's notice was not dismissed, and the page (`route`; nil for a tab's
    /// first page) is not a conversation.
    static func text(_ freePeriod: FreePeriodState?, dismissedFor: String?, route: AppRoute?,
                     paymentsOpen: Bool = true, timeZone: TimeZone = .current) -> String? {
        guard let freePeriod else { return nil }
        let line: String
        if freePeriod.state == "running", freePeriod.endingSoon {
            line = paymentsOpen
                ? FreePeriodText.endingNotice(endsAt: freePeriod.endsAt, timeZone: timeZone)
                : FreePeriodText.endingNoticeNotOpen(endsAt: freePeriod.endsAt, timeZone: timeZone)
        } else if freePeriod.state == "ended", freePeriod.keptOpen, !paymentsOpen {
            line = FreePeriodText.keptOpenNotice
        } else {
            return nil
        }
        if let token = dismissToken(freePeriod), token == dismissedFor { return nil }
        if isConversation(route) { return nil }
        return line
    }

    /// What a dismissal stores: the end it was for (a later period's end shows
    /// again), and for the line after the end its own token, so dismissing the
    /// last days' line does not hide it.
    static func dismissToken(_ freePeriod: FreePeriodState?) -> String? {
        guard let freePeriod, let end = freePeriod.endsAt else { return nil }
        let token = String(Int(end.timeIntervalSince1970))
        return freePeriod.state == "ended" ? token + ":ended" : token
    }

    /// The web's `isConversationPage`: Voice and a thread; and a call.
    static func isConversation(_ route: AppRoute?) -> Bool {
        switch route {
        case .voice?, .call?, .thread?: return true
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
        let paymentsOpen = app.user?.paymentsOpen ?? true
        if let text = FreePeriodNotice.text(freePeriod, dismissedFor: dismissedFor, route: route,
                                            paymentsOpen: paymentsOpen) {
            HStack(alignment: .firstTextBaseline, spacing: 14) {
                Text(text)
                    .font(LooreFont.sans(14, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                // The link and × keep their size; the sentence wraps beside them.
                // No link while no payment can be taken: Account has nothing to
                // choose then.
                if paymentsOpen {
                    Button(FreePeriodText.noticeLink) { app.open(.account(anchor: "subscription")) }
                        .buttonStyle(.plain)
                        .font(LooreFont.sans(14, .light))
                        .foregroundStyle(LooreColor.accent)
                        .fixedSize()
                        .accessibilityIdentifier("freePeriod.notice.subscription")
                }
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
