import SwiftUI
import UniformTypeIdentifiers

/// The state of "Add from other sources" (the Community Archive fetch, the X
/// bookmarks sync and JSON import, the clipper's tokens). It belongs to the
/// References screen, not to the "+" sheet that shows the cards (Peter,
/// 2026-12-16: the section moved into the sheet): closing the sheet cancels no
/// poll, and the @username typed, the status lines and "Syncing…" are there
/// again when it opens. A result that arrives while the cards are not on screen
/// is also said in a toast (web `ExternalImport`'s `onResult`).
@MainActor
@Observable
final class ReferenceSourcesModel {
    private(set) var xStatus: TwitterSyncStatus?
    var caUsername = ""
    private(set) var caStatus: String?
    private(set) var xSyncMessage: String?
    private(set) var syncing = false
    private(set) var importingJSON = false
    private(set) var importMessage: String?
    private(set) var busy = false
    private(set) var tokens: [APITokenRow] = []
    /// The clipper token just made: its dialog shows until "Done, I've saved it".
    private(set) var newToken: String?
    private(set) var tokenMessage: String?
    /// The bookmarks JSON picker (the "+" sheet's one file importer).
    var pickingJSON = false
    /// The X bookmarks connect web view (a sheet over the "+" sheet).
    var connectingX = false
    /// The cards are on screen: the "+" sheet is open with "Add from other
    /// sources" expanded. While not, a result is also said in a toast.
    var cardsShown = false

    @ObservationIgnored private var counts: [String: Int] = [:]
    /// Counts read at least once: a change after that means new references.
    @ObservationIgnored private var countsLoaded = false
    @ObservationIgnored private var pollTask: Task<Void, Never>?
    /// The polls' pace (tests shorten them).
    @ObservationIgnored var archivePollInterval: UInt64 = 5_000_000_000
    @ObservationIgnored var xPollInterval: UInt64 = 3_000_000_000

    // MARK: Words

    static let archiveFetching = "Fetching in the background. The tweets appear in your references as they arrive."
    static let archiveFetchFailed = "Fetch failed."
    static let xSyncFailed = "Sync failed."
    /// The X card's line; "below" is true there.
    static let xRevokedLine = "X access was revoked — reconnect below."
    /// The same as a toast, where nothing is below.
    static let xRevokedToast = "X access was revoked. To reconnect, press the plus and open Add from other sources."
    static let importFailed = "Import failed — is it valid JSON?"
    static let tokenCreateFailed = "Could not create a token."
    static let tokenRevokeFailed = "Could not revoke the token."
    /// How long a result's toast stays.
    static let toastSeconds: Double = 6

    static func xSynced(created: Int) -> String {
        created > 0 ? "Synced — \(created) new bookmark\(created == 1 ? "" : "s")." : "Synced — no new bookmarks."
    }

    static func imported(created: Int, skipped: Int) -> String {
        "Imported \(created) bookmark\(created == 1 ? "" : "s") (\(skipped) already known)."
    }

    /// A result for a card: in the card, and in a toast when the cards are not
    /// on screen (`toast` when the card's words would be false there).
    private func say(_ app: AppState, toast: String) {
        if !cardsShown { app.toasts.show(toast, duration: Self.toastSeconds) }
    }

    // MARK: Calls

    /// The counts are not shown; a change in their sum after the first read
    /// means new references, and the References list refetches.
    func refresh(_ app: AppState) async {
        async let items: ExternalItemsPage? = try? app.api.get(APIPath.externalItems,
                                                               query: [URLQueryItem(name: "per_page", value: "1")])
        async let status: TwitterSyncStatus? = try? app.api.get(APIPath.twitterStatus)
        let (page, x) = await (items, status)
        if let page {
            let before = counts.values.reduce(0, +)
            counts = page.counts
            if countsLoaded && counts.values.reduce(0, +) != before {
                app.signals.post(.referencesChanged)
            }
            countsLoaded = true
        }
        if let x { xStatus = x }
    }

    func refreshTokens(_ app: AppState) async {
        if let list: APITokenList = try? await app.api.get(APIPath.apiTokens) { tokens = list.tokens }
    }

    /// `POST /api/external/community-archive/fetch`, then counts every 5 s, 12 times.
    func fetchCommunityArchive(_ app: AppState) {
        let username = caUsername.jsTrimmed
        guard !username.isEmpty else { return }
        busy = true
        caStatus = nil
        Task {
            defer { busy = false }
            do {
                let _: EmptyResponse = try await app.api.post(APIPath.communityArchiveFetch,
                                                              json: ["username": .string(username)])
                caStatus = Self.archiveFetching
                say(app, toast: Self.archiveFetching)
                pollTask?.cancel()
                let interval = archivePollInterval
                // Weak: the poll ends with the References screen that owns it.
                pollTask = Task { [weak self] in
                    for _ in 0..<12 {
                        try? await Task.sleep(nanoseconds: interval)
                        guard let self, !Task.isCancelled else { return }
                        await self.refresh(app)
                    }
                    app.signals.post(.referencesChanged)
                }
            } catch {
                let line = (error as? APIError)?.serverMessage ?? Self.archiveFetchFailed
                caStatus = line
                say(app, toast: line)
            }
        }
    }

    /// `POST /api/external/twitter/sync`, then status + counts every 3 s, up to 20 times.
    func syncX(_ app: AppState) {
        busy = true
        syncing = true
        xSyncMessage = nil
        let baseline = xStatus?.lastSyncedAt
        let interval = xPollInterval
        Task { [weak self] in
            do {
                let _: EmptyResponse = try await app.api.post(APIPath.twitterSync)
            } catch {
                guard let self else { return }
                let line = (error as? APIError)?.serverMessage ?? Self.xSyncFailed
                self.xSyncMessage = line
                self.syncing = false
                self.busy = false
                self.say(app, toast: line)
                return
            }
            for _ in 0..<20 {
                try? await Task.sleep(nanoseconds: interval)
                guard let self else { return }
                await self.refresh(app)
                if let synced = self.xStatus?.lastSyncedAt, synced != baseline {
                    let line = Self.xSynced(created: self.xStatus?.lastSyncCreated ?? 0)
                    self.xSyncMessage = line
                    self.say(app, toast: line)
                    app.signals.post(.referencesChanged)
                    break
                } else if self.xStatus?.revoked == true {
                    self.xSyncMessage = Self.xRevokedLine
                    self.say(app, toast: Self.xRevokedToast)
                    break
                }
            }
            // Timeout: the web shows nothing more.
            self?.syncing = false
            self?.busy = false
        }
    }

    /// The file is read and posted as the JSON body (`{bookmarks: […]}` for a bare array).
    func importBookmarks(_ url: URL, app: AppState) {
        busy = true
        importingJSON = true
        importMessage = nil
        Task {
            defer {
                importingJSON = false
                busy = false
            }
            do {
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                let data = try Data(contentsOf: url)
                let parsed = try JSONDecoder().decode(JSONValue.self, from: data)
                let body: JSONValue = parsed.arrayValue != nil ? .object(["bookmarks": parsed]) : parsed
                struct Answer: Decodable { var created: Int?; var skipped: Int? }
                let answer: Answer = try await app.api.post(APIPath.bookmarksImport, json: body)
                let line = Self.imported(created: answer.created ?? 0, skipped: answer.skipped ?? 0)
                importMessage = line
                say(app, toast: line)
                await refresh(app)
                app.signals.post(.referencesChanged)
            } catch {
                let line = (error as? APIError)?.serverMessage ?? Self.importFailed
                importMessage = line
                say(app, toast: line)
            }
        }
    }

    func createToken(_ app: AppState) {
        busy = true
        tokenMessage = nil
        Task {
            defer { busy = false }
            do {
                let created: APITokenRow = try await app.api.post(APIPath.apiTokens, json: ["name": "Chrome clipper"])
                newToken = created.token
                await refreshTokens(app)
            } catch {
                let line = (error as? APIError)?.serverMessage ?? Self.tokenCreateFailed
                tokenMessage = line
                say(app, toast: line)
            }
        }
    }

    func revoke(_ id: Int, app: AppState) {
        busy = true
        tokenMessage = nil
        Task {
            defer { busy = false }
            do {
                let _: EmptyResponse = try await app.api.delete(APIPath.apiToken(id))
                tokens.removeAll { $0.id == id }
            } catch {
                let line = (error as? APIError)?.serverMessage ?? Self.tokenRevokeFailed
                tokenMessage = line
                say(app, toast: line)
            }
        }
    }

    /// "Done, I've saved it": the token's plaintext is gone for good.
    func closeNewToken() { newToken = nil }

    /// The "+" sheet has closed: what it presented over itself went with it.
    func sheetClosed() {
        connectingX = false
        pickingJSON = false
    }
}

/// "Add from other sources" in the "+" sheet of References (web
/// `ExternalImport`; on the References screen until Peter moved it into the
/// sheet, 2026-12-16): Community Archive, X bookmarks (sync, connect in a
/// signed-in web view, JSON import) and how to save a web page: Loore in the
/// share sheet on the iPhone (the Chrome clipper's token card in a build without
/// the share extension, as on the web). Everything added here is saved as
/// references. The state is `ReferenceSourcesModel`, owned by the screen; the
/// sheet presents the JSON picker and the new token's dialog
/// (`SaveReferenceSheet`).
struct ReferenceSourcesSection: View {
    @Bindable var model: ReferenceSourcesModel
    /// The Community Archive card's "Import page": the sheet closes first.
    var onOpenImport: () -> Void
    @Environment(AppState.self) private var app
    /// The typed handle is the person's own X account: references or entries? (A.184)
    @State private var ownChoiceOpen = false
    @State private var addressCopied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            communityArchiveCard
            xBookmarksCard.id("x-bookmarks")
            // Rides the Account's "External references" switch (on for new accounts while
            // EXTERNAL_REFERENCES_DEFAULT_ON is on), as on the web. A phone saves pages
            // with Loore in the share sheet (A.171), not the desktop's Chrome clipper.
            switch Self.savePagesCard(externalReferences: app.user?.externalContentEnabled == true,
                                      shareExtension: ShareKeychain.buildHasShareExtension()) {
            case .shareSheet?: shareSheetCard.id("clipper")
            case .clipper?: clipperCard.id("clipper")
            case nil: EmptyView()
            }
        }
        .task {
            await model.refresh(app)
            await model.refreshTokens(app)
        }
        .sheet(isPresented: $model.connectingX) {
            CookieWebFlowSheet(flow: .xBookmarksConnect) { _ in
                // The web shows nothing for `?x_connect=ok|failed`; the card refreshes.
                Task { await model.refresh(app) }
            }
        }
    }

    // MARK: Cards

    private var communityArchiveCard: some View {
        card("Community Archive") {
            (Text("Save someone's tweets from the open Community Archive, which holds the tweets of every account that donated its archive. They are saved as references. To bring in your own tweets as your writing, use the ")
             + Text("[Import page](loore-app://import)").foregroundColor(LooreColor.accent)
             + Text("."))
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(5)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
                .environment(\.openURL, OpenURLAction { _ in
                    onOpenImport()
                    return .handled
                })
            HStack(spacing: 8) {
                TextField("", text: $model.caUsername, prompt: loorePrompt("@username"))
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .modifier(SmallFieldStyle())
                    .accessibilityIdentifier("references.caUsername")
                Button("Fetch tweets") { fetchCommunityArchive() }
                    .buttonStyle(FilledSmallButtonStyle())
                    .disabled(model.busy)
                    .accessibilityIdentifier("references.caFetch")
            }
            if let caStatus = model.caStatus { status(caStatus) }
        }
        // The person's own X handle (A.184): references or entries, asked
        // before anything is saved. The backdrop and Cancel save nothing.
        .looreDialog(isPresented: $ownChoiceOpen) {
            LooreDialogCard(title: OwnTweetsText.choiceTitle) {
                if let handle = app.user?.ownTweetsHandle {
                    DialogBodyText(text: "@\(handle)")
                }
                DialogBodyText(text: OwnTweetsText.choiceText)
                ChoiceButton(title: OwnTweetsText.saveAsReferences, subtitle: OwnTweetsText.saveAsReferencesSub) {
                    ownChoiceOpen = false
                    model.fetchCommunityArchive(app)
                }
                .accessibilityIdentifier("references.ownSaveAsReferences")
                ChoiceButton(title: OwnTweetsText.importAsEntries, subtitle: OwnTweetsText.importAsEntriesSub) {
                    ownChoiceOpen = false
                    // After the dialog has closed: the "+" sheet closes, then
                    // the Import page opens at its card.
                    Task { @MainActor in onOpenImport() }
                }
                .accessibilityIdentifier("references.ownImportAsEntries")
                ChoiceButton(title: "Cancel") { ownChoiceOpen = false }
                    .accessibilityIdentifier("references.ownCancel")
            }
        }
    }

    @ViewBuilder private var xBookmarksCard: some View {
        card("X Bookmarks") {
            if let x = model.xStatus, x.revoked {
                help("X disconnected \(x.handle.map { "(@\($0)) " } ?? "")— access was revoked or expired. Reconnect to resume nightly bookmark sync.")
                Button("Reconnect X") { model.connectingX = true }.buttonStyle(FilledSmallButtonStyle())
            } else if let x = model.xStatus, x.connected {
                help("Connected as @\(x.handle ?? "")" + (day(x.lastSyncedAt).map { " · last synced \($0)" } ?? ""))
                Button(model.syncing ? "Syncing…" : "Sync bookmarks") { model.syncX(app) }
                    .buttonStyle(FilledSmallButtonStyle())
                    .disabled(model.busy)
                if let xSyncMessage = model.xSyncMessage { status(xSyncMessage) }
                help("New bookmarks sync automatically once a night — the button is just for syncing right now.")
                    .padding(.top, 10)
            } else if let x = model.xStatus, x.configured {
                help("Connect your X account to save your X bookmarks here as references. X's API serves roughly the 100 most recent; after that, new bookmarks sync in nightly.")
                Button("Connect X") { model.connectingX = true }
                    .buttonStyle(FilledSmallButtonStyle())
                    .accessibilityIdentifier("references.connectX")
            } else {
                help("Direct sync isn't configured yet. You can still import a bookmarks JSON export:")
            }
            if !(model.xStatus?.configured ?? false) || app.capabilities.craftMode {
                VStack(alignment: .leading, spacing: 8) {
                    if model.xStatus?.configured == true {
                        help("Craft: import a bookmarks JSON export (browser-exporter format) — covers bookmarks beyond the API's recent window.")
                    }
                    Button(model.importingJSON ? "Importing…" : "Import bookmarks JSON") { model.pickingJSON = true }
                        .buttonStyle(GhostSmallButtonStyle())
                        .disabled(model.busy)
                        .accessibilityIdentifier("references.bookmarksJSON")
                    if let importMessage = model.importMessage { status(importMessage) }
                }
                .padding(.top, 14)
            }
        }
    }

    /// How this phone saves a web page to References (the Beta walk of
    /// 2026-12-12 found the Chrome clipper's install steps here and nothing
    /// about the share sheet).
    enum SavePagesCard: Equatable {
        /// Loore in the share sheet (A.171): the iPhone's way.
        case shareSheet
        /// The web's card, in a build without the share extension.
        case clipper
    }

    static func savePagesCard(externalReferences: Bool, shareExtension: Bool) -> SavePagesCard? {
        guard externalReferences else { return nil }
        return shareExtension ? .shareSheet : .clipper
    }

    /// The share sheet's card: PR 873's words for it ("Share → Loore", the
    /// sheet that says "Saved to References" and closes by itself, nothing to
    /// type, the page from Safari as the person sees it) and the clipper card's
    /// sentence about what a saved page is.
    static let shareSheetTitle = "Save from Safari or another app"
    static let shareSheetText = "In Safari or any app that shares a link, tap Share, then Loore. A small sheet says "
        + "“Saved to References” and closes by itself; there is nothing to type. From Safari, Loore saves the page as "
        + "you see it. Saved pages are references, not your writing: they are searchable and quotable, and never enter "
        + "your profile."
    /// Tokens made for the Chrome clipper on a computer stay revocable here.
    static let clipperTokensLabel = "Chrome clipper tokens"

    private var shareSheetCard: some View {
        card(Self.shareSheetTitle) {
            help(Self.shareSheetText)
                .accessibilityIdentifier("references.shareSheet")
            if !model.tokens.isEmpty {
                Text(Self.clipperTokensLabel)
                    .font(LooreFont.sans(12.8, .regular))
                    .foregroundStyle(LooreColor.textSecondary)
                    .padding(.bottom, 8)
                tokenRows
                if let tokenMessage = model.tokenMessage { status(tokenMessage) }
            }
        }
    }

    private var clipperCard: some View {
        card("Chrome clipper") {
            help("Save any open tab into your references with one key press. The extension reads the page in your browser, sends the text to Loore, and closes the tab. Clips are references, not your writing: they are searchable and quotable, and never enter your profile.")
            (Text("Install: open ")
             + Text("[chrome://extensions](loore-app://copy)").font(LooreFont.mono(12.8))
                .foregroundColor(LooreColor.textSecondary)
             + Text(addressCopied ? " (Copied)" : "")
             + Text(", turn on Developer mode, choose “Load unpacked” and pick the ")
             + Text("extension/").font(LooreFont.mono(12.8)).foregroundColor(LooreColor.textSecondary)
             + Text(" folder of the Loore repository. Then paste a token below into the extension’s options. A token can only add references; it cannot read anything."))
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(5)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
                .environment(\.openURL, OpenURLAction { _ in
                    UIPasteboard.general.string = "chrome://extensions"
                    addressCopied = true
                    Task {
                        try? await Task.sleep(nanoseconds: 1_500_000_000)
                        addressCopied = false
                    }
                    return .handled
                })
            if !model.tokens.isEmpty {
                tokenRows
            }
            Button("Create token") { model.createToken(app) }
                .buttonStyle(FilledSmallButtonStyle())
                .disabled(model.busy)
                .accessibilityIdentifier("references.createToken")
            if let tokenMessage = model.tokenMessage { status(tokenMessage) }
        }
    }

    // MARK: Pieces

    /// The clipper's tokens, each with Revoke.
    private var tokenRows: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(model.tokens) { token in
                FlowLayout(spacing: 10, lineSpacing: 4) {
                    Text("loore_\(token.prefix)…")
                        .font(LooreFont.mono(12.8))
                        .foregroundStyle(LooreColor.textSecondary)
                    Text("created \(day(token.createdAt) ?? "?")")
                    Text(day(token.lastUsedAt).map { "last used \($0)" } ?? "never used")
                    Button("Revoke") { model.revoke(token.id, app: app) }
                        .buttonStyle(.plain)
                        .foregroundStyle(LooreColor.accent)
                        .disabled(model.busy)
                }
                .font(LooreFont.sans(12.5, .light))
                .foregroundStyle(LooreColor.textMuted)
            }
        }
        .padding(.bottom, 14)
    }

    private func card<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title)
                .font(LooreFont.serif(19.2, .light, relativeTo: .title3))
                .foregroundStyle(LooreColor.textPrimary)
                .padding(.bottom, 6)
            content()
        }
        .padding(.vertical, 20)
        .padding(.horizontal, 24)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LooreColor.bgCard, in: RoundedRectangle(cornerRadius: LooreRadius.card))
        .overlay(RoundedRectangle(cornerRadius: LooreRadius.card).strokeBorder(LooreColor.border))
        .padding(.bottom, 16)
    }

    private func help(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.sans(12.8, .light))
            .foregroundStyle(LooreColor.textMuted)
            .lineSpacing(5)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.bottom, 14)
    }

    private func status(_ text: String) -> some View {
        Text(text)
            .font(LooreFont.sans(12.8, .light))
            .foregroundStyle(LooreColor.textSecondary)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 10)
            .accessibilityIdentifier("references.status")
    }

    /// "Dec 14, 2026" in the person's own time, as the web's `formatDay` (the
    /// web showed the raw "2026-12-14" before the first-visit stories).
    static func dayText(_ date: Date?, timeZone: TimeZone = .current) -> String? {
        date.map { LooreDateFormat.date($0, relative: false, timeZone: timeZone) }
    }

    private func day(_ date: Date?) -> String? { Self.dayText(date) }

    /// "Fetch tweets": the person's own X account (`ownTweetsHandle`, the one
    /// Loore knows is theirs) gets the choice first (A.184); any other handle
    /// is saved as references at once, as before.
    private func fetchCommunityArchive() {
        let username = model.caUsername.jsTrimmed
        guard !username.isEmpty else { return }
        if OwnTweetsText.sameHandle(username, app.user?.ownTweetsHandle) {
            ownChoiceOpen = true
            return
        }
        model.fetchCommunityArchive(app)
    }
}

/// The one moment a clipper token's plaintext exists on screen (web
/// `NewTokenDialog`): no backdrop dismiss, tap the token to copy.
struct NewTokenDialog: View {
    let token: String
    let onClose: () -> Void
    @State private var copied = false
    /// Stays true after the first tap, so the line about the copy can be read.
    @State private var wasCopied = false

    var body: some View {
        LooreDialogCard(title: "Your clipper token") {
            DialogBodyText(text: "Paste it into the extension's options now. It is shown only this once: Loore keeps just a fingerprint of it, so after you close this there is no way to see it again. If it gets lost, revoke it and create another.")
            Button {
                ClipperTokenCopy.copy(token)
                copied = true
                wasCopied = true
                UIAccessibility.post(notification: .announcement, argument: ClipperTokenCopy.copiedText)
                Task {
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
                    copied = false
                }
            } label: {
                HStack(alignment: .top) {
                    Text(token)
                        .font(LooreFont.mono(13))
                        .foregroundStyle(LooreColor.textPrimary)
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Image(systemName: copied ? "checkmark" : "doc.on.doc")
                        .font(.system(size: 13))
                        .foregroundStyle(copied ? LooreColor.success : LooreColor.textMuted)
                }
                .padding(12)
                .background(LooreColor.bgInput, in: RoundedRectangle(cornerRadius: LooreRadius.control))
                .overlay(RoundedRectangle(cornerRadius: LooreRadius.control).strokeBorder(LooreColor.border))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Copy token to clipboard")
            Text(wasCopied ? ClipperTokenCopy.copiedText : "Tap the token to copy it.")
                .font(LooreFont.sans(12.5, .light))
                .foregroundStyle(LooreColor.textMuted)
            ChoiceButton(title: "Done, I've saved it", subtitle: "Closes this for good.", tone: .accent, action: onClose)
                .accessibilityIdentifier("token.done")
        }
    }
}

private struct SmallFieldStyle: ViewModifier {
    func body(content: Content) -> some View {
        content
            .font(LooreFont.sans(13.6, .light))
            .foregroundStyle(LooreColor.textPrimary)
            .padding(.vertical, 8)
            .padding(.horizontal, 12)
            .background(LooreColor.bgInput, in: RoundedRectangle(cornerRadius: LooreRadius.control))
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.control).strokeBorder(LooreColor.border))
    }
}

/// The source cards' accent-filled button (`buttonStyle`).
private struct FilledSmallButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(LooreFont.sans(13.6, .regular))
            .foregroundStyle(LooreColor.bgDeep)
            .padding(.vertical, 8)
            .padding(.horizontal, 18)
            .background(configuration.isPressed ? LooreColor.accentHover : LooreColor.accent,
                        in: RoundedRectangle(cornerRadius: LooreRadius.control))
            .opacity(isEnabled ? 1 : 0.5)
    }
}

/// `ghostButtonStyle`: outline, muted.
private struct GhostSmallButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(LooreFont.sans(13.6, .regular))
            .foregroundStyle(LooreColor.textMuted)
            .padding(.vertical, 8)
            .padding(.horizontal, 18)
            .overlay(RoundedRectangle(cornerRadius: LooreRadius.control).strokeBorder(LooreColor.border))
            .opacity(isEnabled ? 1 : 0.5)
    }
}
