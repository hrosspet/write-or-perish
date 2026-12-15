import SwiftUI
import UniformTypeIdentifiers

/// "Add from other sources" on References (web `ExternalImport`, shown on the
/// References page since the Import page holds only the person's own writing):
/// Community Archive, X bookmarks (sync, connect in a signed-in web view, JSON
/// import) and how to save a web page: Loore in the share sheet on the iPhone
/// (the Chrome clipper's token card in a build without the share extension,
/// as on the web). Everything added here is saved as
/// references. A PDF someone else wrote is saved from the "+" sheet
/// (`PdfReferencePart`), as on the web.
struct ReferenceSourcesSection: View {
    @Environment(AppState.self) private var app
    @State private var counts: [String: Int] = [:]
    /// Counts read at least once: a change after that means new references.
    @State private var countsLoaded = false
    @State private var xStatus: TwitterSyncStatus?
    @State private var caUsername = ""
    @State private var caStatus: String?
    @State private var xSyncMessage: String?
    @State private var syncing = false
    @State private var importingJSON = false
    @State private var importMessage: String?
    @State private var busy = false
    @State private var tokens: [APITokenRow] = []
    @State private var newToken: String?
    @State private var tokenMessage: String?
    @State private var addressCopied = false
    @State private var pickingJSON = false
    @State private var connectingX = false
    @State private var pollTask: Task<Void, Never>?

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
            await refresh()
            await refreshTokens()
        }
        .onDisappear { pollTask?.cancel() }
        // Disconnect X on Account may have ended the bookmarks connection (#815).
        .onChange(of: app.signals.xBookmarksChanged) { _, _ in Task { await refresh() } }
        .fileImporter(isPresented: $pickingJSON, allowedContentTypes: [.json]) { outcome in
            if case .success(let url) = outcome { importBookmarks(url) }
        }
        .sheet(isPresented: $connectingX) {
            CookieWebFlowSheet(flow: .xBookmarksConnect) { _ in
                // The web shows nothing for `?x_connect=ok|failed`; the card refreshes.
                Task { await refresh() }
            }
        }
        .looreDialog(isPresented: Binding(get: { newToken != nil }, set: { _ in }), dismissOnBackdropTap: false) {
            if let newToken {
                NewTokenDialog(token: newToken) { self.newToken = nil }
            }
        }
    }

    // MARK: Cards

    private var communityArchiveCard: some View {
        card("Community Archive") {
            (Text("Save someone's tweets from the open Community Archive, which holds the tweets of every account that donated its archive. They are saved as references. To bring in your own tweets as your writing, use Import Tweets on the ")
             + Text("[Import page](loore-app://import)").foregroundColor(LooreColor.accent)
             + Text("."))
                .font(LooreFont.sans(12.8, .light))
                .foregroundStyle(LooreColor.textMuted)
                .lineSpacing(5)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 14)
                .environment(\.openURL, OpenURLAction { _ in
                    app.open(.importData)
                    return .handled
                })
            HStack(spacing: 8) {
                TextField("", text: $caUsername, prompt: loorePrompt("@username"))
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .modifier(SmallFieldStyle())
                    .accessibilityIdentifier("references.caUsername")
                Button("Fetch tweets") { fetchCommunityArchive() }
                    .buttonStyle(FilledSmallButtonStyle())
                    .disabled(busy)
                    .accessibilityIdentifier("references.caFetch")
            }
            if let caStatus { status(caStatus) }
        }
    }

    @ViewBuilder private var xBookmarksCard: some View {
        card("X Bookmarks") {
            if let x = xStatus, x.revoked {
                help("X disconnected \(x.handle.map { "(@\($0)) " } ?? "")— access was revoked or expired. Reconnect to resume nightly bookmark sync.")
                Button("Reconnect X") { connectingX = true }.buttonStyle(FilledSmallButtonStyle())
            } else if let x = xStatus, x.connected {
                help("Connected as @\(x.handle ?? "")" + (day(x.lastSyncedAt).map { " · last synced \($0)" } ?? ""))
                Button(syncing ? "Syncing…" : "Sync bookmarks") { syncX() }
                    .buttonStyle(FilledSmallButtonStyle())
                    .disabled(busy)
                if let xSyncMessage { status(xSyncMessage) }
                help("New bookmarks sync automatically once a night — the button is just for syncing right now.")
                    .padding(.top, 10)
            } else if let x = xStatus, x.configured {
                help("Connect your X account to save your X bookmarks here as references. X's API serves roughly the 100 most recent; after that, new bookmarks sync in nightly.")
                Button("Connect X") { connectingX = true }
                    .buttonStyle(FilledSmallButtonStyle())
                    .accessibilityIdentifier("references.connectX")
            } else {
                help("Direct sync isn't configured yet. You can still import a bookmarks JSON export:")
            }
            if !(xStatus?.configured ?? false) || app.capabilities.craftMode {
                VStack(alignment: .leading, spacing: 8) {
                    if xStatus?.configured == true {
                        help("Craft: import a bookmarks JSON export (browser-exporter format) — covers bookmarks beyond the API's recent window.")
                    }
                    Button(importingJSON ? "Importing…" : "Import bookmarks JSON") { pickingJSON = true }
                        .buttonStyle(GhostSmallButtonStyle())
                        .disabled(busy)
                        .accessibilityIdentifier("references.bookmarksJSON")
                    if let importMessage { status(importMessage) }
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
            if !tokens.isEmpty {
                Text(Self.clipperTokensLabel)
                    .font(LooreFont.sans(12.8, .regular))
                    .foregroundStyle(LooreColor.textSecondary)
                    .padding(.bottom, 8)
                tokenRows
                if let tokenMessage { status(tokenMessage) }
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
            if !tokens.isEmpty {
                tokenRows
            }
            Button("Create token") { createToken() }
                .buttonStyle(FilledSmallButtonStyle())
                .disabled(busy)
                .accessibilityIdentifier("references.createToken")
            if let tokenMessage { status(tokenMessage) }
        }
    }

    // MARK: Pieces

    /// The clipper's tokens, each with Revoke.
    private var tokenRows: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(tokens) { token in
                FlowLayout(spacing: 10, lineSpacing: 4) {
                    Text("loore_\(token.prefix)…")
                        .font(LooreFont.mono(12.8))
                        .foregroundStyle(LooreColor.textSecondary)
                    Text("created \(day(token.createdAt) ?? "?")")
                    Text(day(token.lastUsedAt).map { "last used \($0)" } ?? "never used")
                    Button("Revoke") { revoke(token.id) }
                        .buttonStyle(.plain)
                        .foregroundStyle(LooreColor.accent)
                        .disabled(busy)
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

    // MARK: Calls

    /// The counts are not shown; a change in their sum after the first read
    /// means new references, and the list under this section refetches.
    private func refresh() async {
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

    private func refreshTokens() async {
        if let list: APITokenList = try? await app.api.get(APIPath.apiTokens) { tokens = list.tokens }
    }

    /// `POST /api/external/community-archive/fetch`, then counts every 5 s, 12 times.
    private func fetchCommunityArchive() {
        let username = caUsername.jsTrimmed
        guard !username.isEmpty else { return }
        busy = true
        caStatus = nil
        Task {
            defer { busy = false }
            do {
                let _: EmptyResponse = try await app.api.post(APIPath.communityArchiveFetch,
                                                              json: ["username": .string(username)])
                caStatus = "Fetching in the background. The tweets appear in your references below as they arrive."
                pollTask?.cancel()
                pollTask = Task {
                    for _ in 0..<12 {
                        try? await Task.sleep(nanoseconds: 5_000_000_000)
                        if Task.isCancelled { return }
                        await refresh()
                    }
                    app.signals.post(.referencesChanged)
                }
            } catch {
                caStatus = (error as? APIError)?.serverMessage ?? "Fetch failed."
            }
        }
    }

    /// `POST /api/external/twitter/sync`, then status + counts every 3 s, up to 20 times.
    private func syncX() {
        busy = true
        syncing = true
        xSyncMessage = nil
        let baseline = xStatus?.lastSyncedAt
        Task {
            do {
                let _: EmptyResponse = try await app.api.post(APIPath.twitterSync)
            } catch {
                xSyncMessage = (error as? APIError)?.serverMessage ?? "Sync failed."
                syncing = false
                busy = false
                return
            }
            for _ in 0..<20 {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                await refresh()
                if let synced = xStatus?.lastSyncedAt, synced != baseline {
                    let created = xStatus?.lastSyncCreated ?? 0
                    xSyncMessage = created > 0 ? "Synced — \(created) new bookmark\(created == 1 ? "" : "s")."
                        : "Synced — no new bookmarks."
                    app.signals.post(.referencesChanged)
                    break
                } else if xStatus?.revoked == true {
                    xSyncMessage = "X access was revoked — reconnect below."
                    break
                }
            }
            // Timeout: the web shows nothing more.
            syncing = false
            busy = false
        }
    }

    /// The file is read and posted as the JSON body (`{bookmarks: […]}` for a bare array).
    private func importBookmarks(_ url: URL) {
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
                let created = answer.created ?? 0
                importMessage = "Imported \(created) bookmark\(created == 1 ? "" : "s") (\(answer.skipped ?? 0) already known)."
                await refresh()
                app.signals.post(.referencesChanged)
            } catch {
                importMessage = (error as? APIError)?.serverMessage ?? "Import failed — is it valid JSON?"
            }
        }
    }

    private func createToken() {
        busy = true
        tokenMessage = nil
        Task {
            defer { busy = false }
            do {
                let created: APITokenRow = try await app.api.post(APIPath.apiTokens, json: ["name": "Chrome clipper"])
                newToken = created.token
                await refreshTokens()
            } catch {
                tokenMessage = (error as? APIError)?.serverMessage ?? "Could not create a token."
            }
        }
    }

    private func revoke(_ id: Int) {
        busy = true
        tokenMessage = nil
        Task {
            defer { busy = false }
            do {
                let _: EmptyResponse = try await app.api.delete(APIPath.apiToken(id))
                tokens.removeAll { $0.id == id }
            } catch {
                tokenMessage = (error as? APIError)?.serverMessage ?? "Could not revoke the token."
            }
        }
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
