import SwiftUI

// "Delete all my content" (#268), with the web's wording and behaviour: the
// Account page's section and dialog (`AccountPage` `DeleteWritingSection`,
// `DeleteWritingDialog`) and the status bar every other page shows while a
// deletion waits or runs (`DataDeletionBanner`). The content is hidden at
// once and deleted forever after the grace period; until then "Restore my
// content" brings it back. The account, username and settings stay.

/// The requests both places send (web `utils/dataDeletion.js`).
enum ContentDeletion {
    /// `POST /api/account/data/restore` (web `restoreWriting`): the server shows
    /// again exactly what the request hid. Then the user is read again and the
    /// screens that keep a list read it again, so every page shows the content.
    /// A refused restore (the deletion started, or nothing waits any more) reads
    /// the state again, so the section and the status bar show what the server
    /// has; the error is passed on for its words (`failureText`).
    @MainActor
    static func restore(_ app: AppState) async throws {
        do {
            let _: DataDeletionStatus = try await app.forThisSignIn({ try await app.api.post(APIPath.accountDataRestore) },
                                                                    take: app.applyDataDeletion)
        } catch {
            if case APIError.unauthorized = error { throw error }
            await app.refreshDataDeletion()
            throw error
        }
        await app.reloadUser()
        app.contentChanged()
    }

    static let restoreFailed = "Could not restore your content. Please try again."
    /// The server's words for a restore with no deletion waiting (`not_scheduled`).
    static let nothingToRestore = "There is nothing to restore."

    /// A failed restore's line: the server's words (the web's
    /// `e.response.data.error`), else "nothing to restore" for its code, else
    /// the web's line.
    static func failureText(_ error: Error) -> String {
        guard let failure = error as? APIError else { return restoreFailed }
        if let message = failure.serverMessage { return message }
        return failure.code == "not_scheduled" ? nothingToRestore : restoreFailed
    }
}

/// The Account page's section and dialog.
@MainActor
@Observable
final class DeleteContentModel {
    typealias Message = AccountModel.Message

    private let app: AppState
    /// The username typed into the dialog.
    var typed = ""
    /// The deletion request is under way ("Deleting…").
    private(set) var busy = false
    /// Why the request failed, shown in the dialog.
    private(set) var error: String?
    /// "Restore my content" is under way ("Restoring…").
    private(set) var restoring = false
    /// The line under the section (web `deletionMsg`).
    private(set) var message: Message?
    /// The clock the dialog's dates count from (tests pin it).
    @ObservationIgnored var now: () -> Date = { Date() }

    init(app: AppState) {
        self.app = app
    }

    var deletion: DataDeletionStatus? { app.user?.dataDeletion }
    /// Offered when the server sends the state (every server since #268).
    var isAvailable: Bool { deletion != nil }
    var username: String { app.user?.username ?? "" }
    /// The grace period (the web's `grace_days || 30`).
    var days: Int { deletion?.days ?? 30 }

    // MARK: Section

    /// What the section shows (web `DeleteWritingSection`, by `status`).
    enum Section: Equatable {
        /// The content is hidden and can be restored until `until`.
        /// `newWriting`: written or saved since, so it is offered again.
        case restorable(until: Date?, newWriting: Bool)
        /// Waits, and cannot be restored.
        case scheduled(on: Date?)
        case running
        case failed
        /// Nothing waits (never asked, or a deletion that ended): the
        /// description and "Delete all my content…".
        case available
        /// A status the app does not know: the title only, as on the web.
        case other
    }

    /// Once a waiting deletion's date has come it is due: the section says it is
    /// being deleted and offers no restore, until the server's state, read again
    /// when Account opens, says more.
    var section: Section {
        guard let deletion else { return .available }
        switch deletion.status {
        case "scheduled"?:
            if deletion.isDue(at: now()) { return .running }
            return deletion.writingRestorable
                ? .restorable(until: deletion.purgeAt, newWriting: deletion.newWriting)
                : .scheduled(on: deletion.purgeAt)
        case "running"?: return .running
        case "failed"?: return .failed
        case nil, "done"?: return .available
        default: return .other
        }
    }

    static let deletedLead = "Your content is deleted."

    static func restorableText(until: Date?) -> String {
        "You can restore it safely until \(AccountDeletion.formatDate(until)). After that it is deleted forever. "
            + "What you write from now on stays."
    }

    /// Written or saved since the content was deleted (Peter, 2026-10-15).
    var deleteAgainText: String {
        "Since your content was deleted, you have written or saved more. It stays, unless you delete all your "
            + "content again. Then everything is deleted forever on one date, \(days) days after you ask again, "
            + "and you can restore all of it until then."
    }

    static func scheduledText(on date: Date?) -> String {
        "Your content will be deleted forever on \(AccountDeletion.formatDate(date))."
    }

    static let runningText = "Your content is being deleted forever now. This can take a few minutes."
    static let failedText = "Deleting your content did not finish. We have been told and will complete it."

    /// After a deletion that ended: when, and what became of X.
    var doneText: String? {
        guard let deletion, deletion.status == "done" else { return nil }
        var text = "Your content was deleted forever on \(AccountDeletion.formatDate(deletion.finishedAt))."
        if deletion.xConnectionRemoved {
            text += " Loore no longer keeps your X connection and asked X to remove its access. If X still lists "
                + "Loore, remove it yourself: " + AccountDeletion.xRemoveAccessSteps
        }
        return text
    }

    var descriptionText: String {
        "Deletes everything you have written or recorded in Loore, and what Loore made from it: the AI's replies, "
            + "your profile, intentions and other documents, saved references and imports. Your account, username "
            + "and settings stay. You can restore your content safely within \(days) days. After that it is "
            + "deleted forever."
    }

    // MARK: Dialog

    /// The date of a deletion that waits now (the web's `waitingUntil`): asking
    /// again also deletes what was written since, and everything is deleted on
    /// one new date (Peter, 2026-10-15).
    var waitingUntil: Date? { deletion?.restorable(at: now()) == true ? deletion?.purgeAt : nil }
    var again: Bool { waitingUntil != nil }

    /// The day the content is deleted forever if the user confirms now.
    var deletionDate: String { AccountDeletion.formatDate(AccountDeletion.dateAfter(days: days, from: now())) }

    /// The dialog's paragraphs before the username field (web `DeleteWritingDialog`).
    var dialogParagraphs: [String] {
        let date = deletionDate
        var paragraphs = [
            (again
                ? "Loore will also delete all the content added to your account since your content was deleted: "
                : "Loore will delete all the content in your account: ")
                + "your entries and recordings, the AI's replies to you, your profile, intentions, memory and other "
                + "documents, your todo list, drafts, shares, saved references and imports.",
            "Your account stays. You can still sign in, and your username and settings are kept. If other people "
                + "replied to your entries, their replies stay and your entry shows as deleted. Loore keeps a record "
                + "of what your AI use cost, without your name.",
        ]
        if again {
            let oldDate = AccountDeletion.formatDate(waitingUntil)
            let instead = !oldDate.isEmpty && oldDate != date ? ", instead of \(oldDate)" : ""
            paragraphs.append("It disappears at once, for you and for everyone else. The deletion of your earlier "
                + "content moves to the same date: everything is then deleted forever on \(date)\(instead). Until "
                + "then you can restore all of it safely, on the Account page. What you write from now on stays.")
        } else {
            paragraphs.append("It disappears at once, for you and for everyone else. If you change your mind, you "
                + "can restore your content safely within \(days) days, until \(date), on the Account page. After "
                + "that it is deleted forever. What you write from now on stays.")
        }
        if deletion?.xConnected == true {
            paragraphs.append("Loore also forgets your X connection for bookmarks and removes its access on X, at "
                + "once. A restore brings back your saved bookmarks, not the connection: you can connect X again on "
                + "the References page. If X still lists Loore afterwards, remove it yourself: "
                + AccountDeletion.xRemoveAccessSteps)
        }
        return paragraphs
    }

    var confirmTitle: String { busy ? "Deleting…" : "Delete all my content" }

    var confirmSubtitle: String {
        again ? "You can restore all of it until \(deletionDate)." : "You can restore it until \(deletionDate)."
    }

    /// The typed username matches the account's, case and surrounding spaces
    /// aside (as on the web; an empty username never matches).
    var matches: Bool { !username.isEmpty && typed.jsTrimmed.lowercased() == username.lowercased() }
    var canConfirm: Bool { matches && !busy }

    static let deleteFailed = "Could not delete your content. Please try again."
    static let restoredText = "Your content is restored."

    /// The dialog opens empty, and the section's last line goes (web `onOpen`).
    func dialogOpened() {
        typed = ""
        error = nil
        message = nil
    }

    // MARK: Requests

    /// `GET /api/account/data` when the page opens (web `AccountPage`): the user
    /// was read when the app loaded, so whether something was written since a
    /// deletion (`new_writing`) may be stale. A failure keeps the loaded state.
    func refresh() async {
        await app.refreshDataDeletion()
    }

    /// `DELETE /api/account/data {"confirm": "<username>"}` (the server refuses
    /// any other confirmation). Nothing is sent until the username matches. On
    /// success the section shows the server's state, the user is read again and
    /// the screens' lists follow; asked again, the section says what happened to
    /// what was written since. A failure shows the server's words, else the web's
    /// line, in the dialog, and changes nothing; when the earlier deletion has
    /// started meanwhile, the user is read again so the section says so.
    /// Returns true when the dialog should close.
    func requestDeletion() async -> Bool {
        guard canConfirm else { return false }
        let wasAgain = again
        busy = true
        error = nil
        defer { busy = false }
        do {
            let status: DataDeletionStatus = try await self.app.forThisSignIn({
                try await self.app.api.send(.json(.delete, APIPath.accountData, .object(["confirm": .string(typed.jsTrimmed)])))
            }, take: self.app.applyDataDeletion)
            message = wasAgain && status.purgeAt != nil
                ? Message(kind: .success, text: "What you wrote since is deleted too. You can restore all of it until "
                    + "\(AccountDeletion.formatDate(status.purgeAt)).")
                : nil
            app.contentChanged()
            let app = app
            Task { await app.reloadUser() }
            return true
        } catch let failure as APIError {
            if failure.code == "already_running" {
                let app = app
                Task { await app.reloadUser() }
            }
            error = failure.serverMessage ?? Self.deleteFailed
        } catch {
            self.error = Self.deleteFailed
        }
        return false
    }

    /// "Restore my content" (web `restoreDeletedWriting`). A refused restore has
    /// read the state again, so the section shows what the server has, with the
    /// server's words under it.
    func restore() async {
        guard !restoring else { return }
        restoring = true
        message = nil
        defer { restoring = false }
        do {
            try await ContentDeletion.restore(app)
            message = Message(kind: .success, text: Self.restoredText)
        } catch {
            message = Message(kind: .error, text: ContentDeletion.failureText(error))
        }
    }
}

/// The section above "Delete my account" (anchor `delete-data`, where the web's
/// reminder links).
struct DeleteContentSection: View {
    @Bindable var model: DeleteContentModel
    @State private var dialogShown = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Delete all my content")
                .font(LooreFont.serif(18.4, .light, relativeTo: .title3))
                .foregroundStyle(LooreColor.textPrimary)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, 4)
            content
            if let message = model.message {
                Text(message.text)
                    .font(LooreFont.sans(12.5, .light))
                    .foregroundStyle(message.kind == .error ? LooreColor.error : LooreColor.textMuted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("deleteContent.message")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .sheet(isPresented: $dialogShown) {
            DeleteContentSheet(model: model)
        }
    }

    @ViewBuilder private var content: some View {
        switch model.section {
        case .restorable(let until, let newWriting):
            Text(DeleteContentModel.deletedLead)
                .font(LooreFont.sans(13.6, .regular))
                .foregroundStyle(LooreColor.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("deleteContent.deleted")
            sectionText(DeleteContentModel.restorableText(until: until))
            Button(model.restoring ? "Restoring…" : "Restore my content") {
                Task { await model.restore() }
            }
            .buttonStyle(.loorePrimary)
            .disabled(model.restoring)
            .accessibilityIdentifier("deleteContent.restore")
            if newWriting {
                sectionText(model.deleteAgainText)
                    .padding(.top, 8)
                deleteButton
                    .disabled(model.restoring)
            }
        case .scheduled(let date):
            sectionText(DeleteContentModel.scheduledText(on: date))
        case .running:
            sectionText(DeleteContentModel.runningText)
        case .failed:
            sectionText(DeleteContentModel.failedText)
        case .available:
            if let done = model.doneText {
                sectionText(done)
            }
            sectionText(model.descriptionText)
            deleteButton
        case .other:
            EmptyView()
        }
    }

    /// Opens the dialog; nothing is deleted from here.
    private var deleteButton: some View {
        Button {
            model.dialogOpened()
            dialogShown = true
        } label: {
            Text("Delete all my content…").foregroundStyle(LooreColor.error)
        }
        .buttonStyle(.looreOutline)
        .accessibilityIdentifier("deleteContent.open")
    }

    private func sectionText(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.textMuted)
            .lineSpacing(4)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// The web's `DeleteWritingDialog` as a sheet (it is long, and has a text field
/// the keyboard must not cover), as "Delete my account" is. The delete choice
/// has the destructive role and stays disabled until the username is typed;
/// "Keep my content" and a swipe down change nothing (off while the request runs).
struct DeleteContentSheet: View {
    @Bindable var model: DeleteContentModel
    @Environment(\.dismiss) private var dismiss
    @FocusState private var fieldFocused: Bool

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("Delete all your content?")
                    .font(LooreFont.dialogTitle)
                    .foregroundStyle(LooreColor.textPrimary)
                    .accessibilityAddTraits(.isHeader)
                    .padding(.bottom, 2)
                ForEach(model.dialogParagraphs, id: \.self) { paragraph in
                    DialogBodyText(text: paragraph)
                }
                (Text("To confirm, type your username, ") + Text(model.username).fontWeight(.semibold) + Text("."))
                    .font(LooreFont.body)
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineSpacing(5)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityHidden(true)
                TextField("", text: $model.typed)
                    .textFieldStyle(LooreTextFieldStyle(isFocused: fieldFocused))
                    .focused($fieldFocused)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.done)
                    .onSubmit(confirm)
                    .accessibilityLabel("To confirm, type your username, \(model.username).")
                    .accessibilityIdentifier("deleteContent.confirmField")
                if let error = model.error {
                    Text(error)
                        .font(LooreFont.body)
                        .foregroundStyle(LooreColor.error)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("deleteContent.error")
                }
                VStack(spacing: 8) {
                    ChoiceButton(title: model.confirmTitle, subtitle: model.confirmSubtitle, tone: .destructive,
                                 role: .destructive, action: confirm)
                        .disabled(!model.canConfirm)
                        .opacity(model.canConfirm ? 1 : 0.45)
                        .accessibilityIdentifier("deleteContent.confirm")
                    // Off while the request runs, as a swipe down is: closed, the sheet would not say when it failed.
                    ChoiceButton(title: "Keep my content") { dismiss() }
                        .disabled(model.busy)
                        .opacity(model.busy ? 0.45 : 1)
                        .accessibilityIdentifier("deleteContent.keep")
                }
                .padding(.top, 4)
            }
            .padding(LooreSpacing.gutter)
            .frame(maxWidth: 520, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .scrollDismissesKeyboard(.interactively)
        .presentationDetents([.large])
        .presentationBackground(LooreColor.bgCard)
        .interactiveDismissDisabled(model.busy)
    }

    /// The button and the keyboard's Done (the web's Enter): only with the username typed.
    private func confirm() {
        guard model.canConfirm else { return }
        fieldFocused = false
        Task {
            if await model.requestDeletion() { dismiss() }
        }
    }
}

// MARK: - The status bar on every other page

/// While a deletion waits or runs, every page but Account says so at its top
/// (web `DataDeletionBanner`): an uppercase label, the sentence, and "Restore
/// my content" while it can be restored. Not on Account, whose section says
/// the same with the same button.
enum DataDeletionNotice {
    /// Whether `route`'s page shows it (nil: a tab's first page).
    static func shows(_ deletion: DataDeletionStatus?, route: AppRoute?) -> Bool {
        guard let deletion, deletion.isPending else { return false }
        if case .account? = route { return false }
        return true
    }

    /// Running, or waiting past its date (due: the server starts it): the bar
    /// says it is being deleted and offers no restore.
    static func isDeleting(_ deletion: DataDeletionStatus, now: Date) -> Bool {
        deletion.status == "running" || deletion.isDue(at: now)
    }

    /// When the bar shows a deletion that is due or running, the state is read
    /// again: it may have finished, or the server may say otherwise.
    static func readsAgain(_ deletion: DataDeletionStatus, now: Date) -> Bool {
        isDeleting(deletion, now: now)
    }

    static func offersRestore(_ deletion: DataDeletionStatus, now: Date) -> Bool {
        deletion.restorable(at: now)
    }

    static func label(_ deletion: DataDeletionStatus, now: Date = Date()) -> String {
        isDeleting(deletion, now: now) ? "DELETING YOUR CONTENT" : "CONTENT DELETED"
    }

    static func text(_ deletion: DataDeletionStatus, now: Date = Date()) -> String {
        if isDeleting(deletion, now: now) { return "Your content is being deleted forever now." }
        let date = AccountDeletion.formatDate(deletion.purgeAt)
        if deletion.writingRestorable {
            return "You can restore your content safely until \(date). After that it is deleted forever."
        }
        return "Your content will be deleted forever on \(date)."
    }
}

/// The bar at the top of a page of a tab (`TabStack`, with the free period's
/// notice): `route` is the page's, nil for the tab's first page.
struct DataDeletionNoticeBar: View {
    let route: AppRoute?
    @Environment(AppState.self) private var app
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        let deletion = app.user?.dataDeletion
        let now = Date()
        if let deletion, DataDeletionNotice.shows(deletion, route: route) {
            VStack(alignment: .leading, spacing: 8) {
                Text(DataDeletionNotice.label(deletion, now: now))
                    .font(LooreFont.eyebrow)
                    .tracking(1.3)
                    .foregroundStyle(LooreColor.accent)
                    .fixedSize(horizontal: false, vertical: true)
                Text(DataDeletionNotice.text(deletion, now: now))
                    .font(LooreFont.sans(14, .light))
                    .foregroundStyle(LooreColor.textSecondary)
                    .lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if DataDeletionNotice.offersRestore(deletion, now: now) {
                    Button(busy ? "Restoring…" : "Restore my content") { restore() }
                        .buttonStyle(.loorePrimary)
                        .disabled(busy)
                        .accessibilityIdentifier("dataDeletion.notice.restore")
                }
                if let error {
                    Text(error)
                        .font(LooreFont.sans(13, .light))
                        .foregroundStyle(LooreColor.error)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("dataDeletion.notice.error")
                }
            }
            .padding(.horizontal, LooreSpacing.gutter)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            // The web's `--accent-subtle` over the page colour.
            .background(LooreColor.accentSubtle)
            .background(LooreColor.bgDeep)
            .overlay(alignment: .bottom) {
                Rectangle().fill(LooreColor.border).frame(height: 1)
            }
            .accessibilityElement(children: .contain)
            .accessibilityLabel("Content deleted")
            .accessibilityIdentifier("dataDeletion.notice")
            .task {
                if DataDeletionNotice.readsAgain(deletion, now: Date()) { await app.refreshDataDeletion() }
            }
        }
    }

    /// The web's `restore`: a failure says why under the sentence. A refused
    /// restore has read the state again; when that ends the bar (nothing waits
    /// any more), the server's words are said in a toast instead.
    private func restore() {
        guard !busy else { return }
        busy = true
        error = nil
        Task {
            do {
                try await ContentDeletion.restore(app)
            } catch {
                let text = ContentDeletion.failureText(error)
                self.error = text
                if !DataDeletionNotice.shows(app.user?.dataDeletion, route: route) { app.toasts.show(text) }
            }
            busy = false
        }
    }
}
