import Foundation
import Observation

/// The Account page's logic (web `AccountPage`, map E §6): username, the
/// email verification flow (one request in flight at a time), X connect and
/// disconnect, and the settings rows that save on change.
@MainActor
@Observable
final class AccountModel {
    struct Message: Equatable {
        enum Kind { case success, info, error }
        var kind: Kind
        var text: String
    }

    /// `?x_login=<outcome>` after Connect X (#311).
    static let xLoginMessages: [String: Message] = [
        "linked": Message(kind: .success, text: "X connected. Sign in with X now opens this account."),
        "cancelled": Message(kind: .info, text: "X was not connected."),
        "failed": Message(kind: .error, text: "Could not read your X account. Please try again."),
        // Started many times from this network (backend/oauth.py).
        "wait": Message(kind: .error, text: "Connect X was started many times from this network. Please wait a few minutes, then try again."),
        "other_x": Message(kind: .error, text: "This account is already connected to a different X account."),
        "taken": Message(kind: .error, text: "That X account already signs in to another Loore account, so it can't be connected here. If that account was made by accident, write to info@loore.org and we'll remove it so you can connect X here."),
        "taken_placeholder": Message(kind: .error, text: "An account was set up for that X account, but it can't be opened now. Write to info@loore.org."),
        // The web's question at /prepared-account (#714). Its answer needs
        // the X proof the sheet's web session held, which closed with it.
        "prepared": Message(kind: .info, text: "Loore prepared an account for that X account. To open it, use Connect X in Settings on the Loore website."),
    ]

    /// The outcome of the Connect X web flow from the frontend page it
    /// landed on: `x_login=<outcome>` on the Account page, or "prepared"
    /// when the server asked about a prepared account (#714).
    static func xConnectOutcome(_ url: URL) -> String? {
        if url.path == "/prepared-account" { return "prepared" }
        return URLComponents(url: url, resolvingAgainstBaseURL: false)?
            .queryItems?.first { $0.name == "x_login" }?.value
    }

    private let app: AppState

    var username = ""
    var usernameSaving = false
    var usernameMessage: Message?

    var emailInput = ""
    private(set) var emailSaving = false
    var emailMessage: Message?
    /// The web's `emailInFlight` ref: a double tap must not mail two links.
    private var emailInFlight = false

    var xMessage: Message?
    private(set) var xSaving = false

    /// Fields saving right now (`default_privacy_level`, …): their selects are disabled.
    private(set) var savingFields: Set<String> = []

    init(app: AppState) {
        self.app = app
        username = app.user?.username ?? ""
    }

    var user: CurrentUser? { app.user }

    // MARK: Username

    static func usernameError(_ value: String) -> String? {
        let v = value.jsTrimmed
        if v.isEmpty { return "Username cannot be empty." }
        if v.jsLength > 64 { return "Username must be 64 characters or fewer." }
        if !JSRegex.test(v, "^[a-zA-Z0-9_]+$") { return "Only letters, numbers, and underscores allowed." }
        return nil
    }

    var usernameUnchanged: Bool { username.jsTrimmed == (user?.username ?? "") }

    func saveUsername() async {
        if let error = Self.usernameError(username) {
            usernameMessage = Message(kind: .error, text: error)
            return
        }
        usernameSaving = true
        usernameMessage = nil
        defer { usernameSaving = false }
        do {
            _ = try await app.updateUser(["username": .string(username.jsTrimmed)])
            usernameMessage = Message(kind: .success, text: "Username updated.")
        } catch let error as APIError {
            usernameMessage = Message(kind: .error, text: error.userMessage(fallback: "Failed to update username."))
        } catch {
            usernameMessage = Message(kind: .error, text: "Failed to update username.")
        }
    }

    // MARK: Email (#260)

    /// "Confirmation link sent to …" / "… has expired." (nil without a pending address).
    var pendingNotice: String? {
        guard let pending = user?.pendingEmail else { return nil }
        if user?.pendingEmailExpired == true { return "The confirmation link sent to \(pending) has expired." }
        return "Confirmation link sent to \(pending). Open it to make it your sign-in address. Nothing after a few minutes? Check the spelling; an address that already signs in to Loore can't be added here."
    }

    var resendTitle: String { user?.pendingEmailExpired == true ? "Send a new link" : "Resend" }

    var emailHelper: String {
        user?.email != nil
            ? "The new address becomes yours once you confirm it from the link we send to it."
            : "You currently sign in with X only."
    }

    /// "Remove email" only when the account also signs in with X.
    var showsRemoveEmail: Bool { user?.email != nil && user?.twitterLogin == true }

    /// `POST /api/dashboard/email {email}`; at most one request in flight.
    func sendEmailLink(_ address: String, resend: Bool = false) async {
        let value = address.jsTrimmed
        guard !value.isEmpty, !emailInFlight else { return }
        emailInFlight = true
        emailSaving = true
        emailMessage = nil
        defer {
            emailInFlight = false
            emailSaving = false
        }
        do {
            let _: EmailState = try await app.forThisSignIn({
                try await app.api.post(APIPath.email, json: ["email": .string(value)])
            }, take: app.applyEmailState)
            emailInput = ""
            if resend {
                emailMessage = Message(kind: .success, text: "New link sent. The earlier one no longer works.")
            }
        } catch let error as APIError {
            emailMessage = Message(kind: .error, text: error.userMessage(fallback: "Could not send the confirmation email."))
        } catch {
            emailMessage = Message(kind: .error, text: "Could not send the confirmation email.")
        }
    }

    /// `DELETE /api/dashboard/email/pending`, adopting the server's email state.
    func cancelPendingEmail() async {
        guard !emailInFlight else { return }
        emailInFlight = true
        emailSaving = true
        emailMessage = nil
        defer {
            emailInFlight = false
            emailSaving = false
        }
        do {
            let _: EmailState = try await app.forThisSignIn({ try await app.api.delete(APIPath.emailPending) },
                                                            take: app.applyEmailState)
        } catch {
            emailMessage = Message(kind: .error, text: "Could not cancel the pending change.")
        }
    }

    /// `DELETE /api/dashboard/email` (only offered with X login).
    func removeEmail() async {
        guard !emailInFlight else { return }
        emailInFlight = true
        emailSaving = true
        emailMessage = nil
        defer {
            emailInFlight = false
            emailSaving = false
        }
        do {
            let _: EmailState = try await app.forThisSignIn({ try await app.api.delete(APIPath.email) },
                                                            take: app.applyEmailState)
            emailMessage = Message(kind: .success, text: "Email removed. You sign in with X.")
        } catch let error as APIError {
            emailMessage = Message(kind: .error, text: error.userMessage(fallback: "Could not remove the email."))
        } catch {
            emailMessage = Message(kind: .error, text: "Could not remove the email.")
        }
    }

    // MARK: X (#311)

    var xConnectedText: String? {
        guard user?.twitterLogin == true else { return nil }
        return user?.twitterHandle.map { "Connected as @\($0)" } ?? "Connected"
    }

    var xHelper: String {
        user?.twitterLogin == true ? "Sign in with X opens this account."
            : "Lets you sign in with X as well. X will ask you to allow Loore."
    }

    /// An X-only account cannot disconnect (it would have no way to sign in).
    var showsDisconnectX: Bool { user?.twitterLogin == true && user?.email != nil }

    /// The Connect X web flow came back with `x_login=<outcome>` (unknown → no message).
    func xLoginReturned(_ outcome: String?) async {
        xMessage = outcome.flatMap { Self.xLoginMessages[$0] }
        await app.loadUser()
    }

    // MARK: Disconnect X (#494, #815)

    /// The question Disconnect X asks an account whose X bookmarks also sync to
    /// Loore (web `DisconnectXDialog`).
    var disconnectXAsked = false

    /// "Disconnect X" (web `startDisconnectX`). Disconnecting revokes Loore's access
    /// at X (Peter, 2026-10-09: "I explicitly asked for revoke"). The X bookmarks
    /// connection is separate, and Loore can't know whether it should end too, so an
    /// account that has one is asked; any other disconnects at once. Whether it has
    /// one is read again first (`GET /api/account/data`, the web reads it when its
    /// Account page opens): a connection made on Import or on the web since the app
    /// loaded the user must not be kept without asking. If that read fails, the
    /// user loaded with the app decides.
    func startDisconnectX() async {
        guard !xSaving else { return }
        xSaving = true
        xMessage = nil
        let _: DataDeletionStatus? = try? await app.forThisSignIn({ try await app.api.get(APIPath.accountData) },
                                                                  take: app.applyDataDeletion)
        xSaving = false
        if user?.dataDeletion?.xConnected == true {
            disconnectXAsked = true
        } else {
            await disconnectX(endBookmarkSync: false)
        }
    }

    /// `DELETE /api/dashboard/x`, with `{"end_bookmark_sync": true}` when the user
    /// chose to stop the bookmark sync too; no body otherwise (the web's request,
    /// and the server keeps the connection without the flag). The question closes
    /// either way; the X row says what happened.
    func disconnectX(endBookmarkSync: Bool) async {
        xSaving = true
        xMessage = nil
        defer { xSaving = false }
        do {
            let request = endBookmarkSync
                ? APIRequest.json(.delete, APIPath.disconnectX, .object(["end_bookmark_sync": .bool(true)]))
                : APIRequest(.delete, APIPath.disconnectX)
            let answer: DisconnectXAnswer = try await app.forThisSignIn({ try await app.api.send(request) },
                                                                        take: { app.markXDisconnected(bookmarkSync: $0.bookmarkSync) })
            disconnectXAsked = false
            xMessage = Message(kind: .success, text: Self.disconnectXMessage(answer))
        } catch let error as APIError {
            disconnectXAsked = false
            xMessage = Message(kind: .error, text: error.userMessage(fallback: "Could not disconnect X."))
        } catch {
            disconnectXAsked = false
            xMessage = Message(kind: .error, text: "Could not disconnect X.")
        }
    }

    /// What Disconnect X did, in the web's words (`disconnectXMessage`): what became
    /// of the bookmark sync, and whether X confirmed that Loore's access is gone;
    /// otherwise the steps to remove Loore on X.
    static func disconnectXMessage(_ answer: DisconnectXAnswer) -> String {
        var parts = ["X disconnected. You sign in with email."]
        if answer.bookmarkSync == .kept {
            parts.append("Your X bookmarks keep syncing, so X still lists Loore as an app with access to your account.")
            return parts.joined(separator: " ")
        }
        if answer.bookmarkSync == .ended {
            parts.append("Bookmark sync has stopped; bookmarks already in Loore stay.")
        }
        parts.append(answer.xAccessRemoved
            ? "Loore has removed its access on X."
            : "X may still list Loore as an app with access to your account. To remove it: \(AccountDeletion.xRemoveAccessSteps)")
        return parts.joined(separator: " ")
    }

    // MARK: Sign out everywhere (A.153)

    /// The row's helper (web `AccountPage`): the web's first sentence; the second
    /// names the phone's Logout, which is in More, where the web's names the
    /// browser's menu.
    static let signOutEverywhereHelper = "Signs you out on every browser and phone, this one too. "
        + "Logout in More signs out only this phone."

    /// The web's line when the server gives no words.
    static let signOutEverywhereFailed = "Could not sign out everywhere. Please try again."

    /// The question before it (web `SignOutEverywhereDialog`): it ends every
    /// sign-in of the account, this phone's too.
    var signOutEverywhereAsked = false
    private(set) var signOutEverywhereBusy = false
    /// Why the server refused, shown in the question.
    private(set) var signOutEverywhereError: String?

    func askSignOutEverywhere() {
        signOutEverywhereError = nil
        signOutEverywhereAsked = true
    }

    /// Cancel, or a tap outside: nothing is sent and nothing changes.
    func closeSignOutEverywhere() {
        signOutEverywhereAsked = false
        signOutEverywhereError = nil
    }

    /// `POST /auth/sign-out-everywhere` with `{}` as JSON, as the web sends it (the
    /// server refuses any other body). Only a 2xx answer signs this phone out
    /// (`AppState.signedOutEverywhere`): the server answers JSON, never a redirect,
    /// so a redirect is a failure too. A failure keeps the question open with
    /// the server's words, else the web's line, and the account as it was; a 401
    /// signs out as anywhere in the app.
    func signOutEverywhere() async {
        guard !signOutEverywhereBusy else { return }
        signOutEverywhereBusy = true
        signOutEverywhereError = nil
        do {
            let (_, response) = try await app.api.data(
                for: APIRequest.json(.post, APIPath.signOutEverywhere, .object([:])))
            guard (200..<300).contains(response.statusCode) else {
                throw APIError.server(status: response.statusCode, body: nil)
            }
            signOutEverywhereBusy = false
            signOutEverywhereAsked = false
            await app.signedOutEverywhere()
            return
        } catch let error as APIError {
            signOutEverywhereError = error.userMessage(fallback: Self.signOutEverywhereFailed)
        } catch {
            signOutEverywhereError = Self.signOutEverywhereFailed
        }
        signOutEverywhereBusy = false
    }

    // MARK: Background tasks (#599, web AccountPage `#background-tasks`)

    /// The web's `PROVIDER_NAMES`.
    static let providerNames = ["anthropic": "Anthropic", "openai": "OpenAI"]

    /// The provider of the user's default model (web `ownProviderName`).
    static func ownProviderName(_ user: CurrentUser?) -> String {
        user?.profileProvider.flatMap { providerNames[$0] } ?? "your default model's provider"
    }

    /// The select's value: "both", "one", or "" before an answer, when no option
    /// is selected ("Not answered yet": no answer is not a no).
    var backgroundTasksChoice: String {
        switch user?.profileBothProviders {
        case true?: return "both"
        case false?: return "one"
        case nil: return ""
        }
    }

    /// The web's two options.
    var backgroundTasksOptions: [(String, String)] {
        [("both", "Anthropic and OpenAI"), ("one", "\(Self.ownProviderName(user)) only")]
    }

    /// What still goes to OpenAI for an account whose own provider is Anthropic, whatever it answers.
    static let openAIPathsNote =
        "Two things use OpenAI whichever you choose: turning recordings into text and reading text aloud. If you keep to Anthropic, Glean uses Anthropic's Haiku, and search by meaning is off, because search data is computed by OpenAI."

    /// The note under the helper: only when the account's own provider is Anthropic.
    static func backgroundTasksNote(_ user: CurrentUser?) -> String? {
        ownProviderName(user) == providerNames["anthropic"] ? openAIPathsNote : nil
    }

    /// The web's helper under the row.
    static func backgroundTasksHelper(_ user: CurrentUser?) -> String {
        let own = ownProviderName(user)
        return "Loore does some work in the background, such as building your profile from your writing. "
            + "In our tests, using both gave the best results. With both, your writing can be read by OpenAI's "
            + "and Anthropic's models. With \(own) only, all of it stays with \(own)"
            + (user?.profileBothProviders == nil ? ", as it does until you answer." : ".")
    }

    /// Set when a change did not save: a no that did not reach the server must
    /// not look given (web `providersError`).
    var backgroundTasksError: String?

    static let answerSaveFailed = "Couldn't save your answer. Please try again."

    /// `PUT /api/dashboard/user {profile_both_providers: true|false}`; the answer
    /// replaces the user. A failure says so and the select keeps the saved answer.
    func saveBackgroundTasks(both: Bool) async {
        guard !isSaving("profile_both_providers") else { return }
        savingFields.insert("profile_both_providers")
        backgroundTasksError = nil
        defer { savingFields.remove("profile_both_providers") }
        do {
            _ = try await app.updateUser(["profile_both_providers": .bool(both)])
        } catch {
            backgroundTasksError = Self.answerSaveFailed
        }
    }

    // MARK: Settings

    /// `PUT /api/dashboard/user {field: value}`; errors are silent (web).
    func saveField(_ field: String, _ value: JSONValue) async {
        savingFields.insert(field)
        defer { savingFields.remove(field) }
        _ = try? await app.updateUser([field: value])
    }

    func isSaving(_ field: String) -> Bool { savingFields.contains(field) }

    // MARK: Loore's voice

    /// The name of the voice Loore reads in, for the row that opens the web's
    /// voices page. Nil, and no row, while the server has no choice of voices.
    private(set) var voiceName: String?

    /// Read when the page opens and when a web sheet over it closes (the voice
    /// is chosen there). No choice on the server takes the row away; no answer
    /// leaves what is shown.
    func loadVoice() async {
        do {
            let choice: VoiceChoice = try await app.api.get(APIPath.voices)
            voiceName = choice.inUse?.name
        } catch let error as APIError where error.status == 404 {
            voiceName = nil
        } catch {}
    }

    /// The line under a switch whose change did not save, when the server gives no words.
    static let saveFailed = "Couldn't save your choice. Please try again."

    /// External references' helper text up to its link to the References page (the
    /// view adds the link and `externalReferencesHelperEnd`), the web's words.
    static let externalReferencesHelperLead =
        "Let Loore also search your saved external references (imported tweets, bookmarks and clipped web "
        + "pages) during conversations, and quote what it finds. Your own archive is always searchable; this "
        + "switch only adds references. When it is off, the Chrome clipper does not save pages, and Loore does "
        + "not index your saved references or read them for its nightly digest; they stay on your References "
        + "page. Add bookmarks or set up the Chrome clipper on the "

    /// The same on an iPhone with Loore in the share sheet (A.171), which is how
    /// a phone saves a page; its References page shows that instead of the
    /// clipper's install steps (the Beta walk of 2026-12-12).
    static let externalReferencesHelperLeadShareSheet =
        "Let Loore also search your saved external references (imported tweets, bookmarks and clipped web "
        + "pages) during conversations, and quote what it finds. Your own archive is always searchable; this "
        + "switch only adds references. When it is off, Loore in the share sheet and the Chrome clipper do not "
        + "save pages, and Loore does not index your saved references or read them for its nightly digest; they "
        + "stay on your References page. See how to save pages with the share sheet, or add bookmarks, on the "

    static func externalReferencesHelperLead(shareSheet: Bool) -> String {
        shareSheet ? externalReferencesHelperLeadShareSheet : externalReferencesHelperLead
    }
    /// What follows the link: the sentence's full stop. No "Experimental" since
    /// 2026-12-11 (Peter: "It's no longer experimental, I've been using it for months").
    static let externalReferencesHelperEnd = "."

    // MARK: On/off settings (Peter, 2026-12-04: one switch design for every on/off)

    /// The Account screen's on/off settings besides Glean, in the web's order. Each
    /// is a pill switch like Glean's (until 2026-12-04 an Off / On select, as on the
    /// web): the same field, saved through the same request, to the same accounts.
    enum Switch: String, CaseIterable {
        case externalReferences = "external_content_enabled"
        case publicSharing = "public_sharing_enabled"
        case craftMode = "craft_mode"

        /// The field `PUT /api/dashboard/user` sends.
        var field: String { rawValue }

        /// The setting's name, the web's row label (the switch's accessibility label).
        var name: String {
            switch self {
            case .externalReferences: return "External references"
            case .publicSharing: return "Public sharing"
            case .craftMode: return "Craft mode"
            }
        }

        /// The web's helper text under the row, unchanged. External references' has a
        /// link to the References page, so the view writes it (`AccountForm.externalHelper`).
        /// Public sharing's "Experimental" stays in the helper, as the web has it; the
        /// select's "On (experimental)" option has no place on a switch.
        var helper: String? {
            switch self {
            case .externalReferences:
                return nil
            case .publicSharing:
                return "The public side of Loore: publish shares to your public page and the Commons, and respond in "
                    + "public threads. Experimental. Off takes your public pieces and replies off the open web and the "
                    + "Commons. A note set to Public stays readable by signed-in members until you set it to Private."
            case .craftMode:
                return "Shows extra controls for people who want to steer the details: privacy and AI usage on each "
                    + "entry, the auto-generate switch and model picker on threads, audio upload, prompt editing and "
                    + "data export. Off is the simpler Loore. Menu items and controls added by craft mode carry the "
                    + "sliders icon."
            }
        }

        /// The switch's test identifier (`account.<…>`).
        var identifier: String {
            switch self {
            case .externalReferences: return "account.externalReferences"
            case .publicSharing: return "account.publicSharing"
            case .craftMode: return "account.craftMode"
            }
        }
    }

    /// Who is offered each switch (the web's flags): External references and Public
    /// sharing where the server makes them available, Craft mode for everyone.
    func shows(_ setting: Switch) -> Bool {
        guard let user else { return false }
        switch setting {
        case .externalReferences: return user.externalContentAvailable
        case .publicSharing: return user.shareV1Available
        case .craftMode: return true
        }
    }

    /// The saved value the switch shows.
    func isOn(_ setting: Switch) -> Bool {
        switch setting {
        case .externalReferences: return user?.externalContentEnabled == true
        case .publicSharing: return user?.publicSharingEnabled == true
        case .craftMode: return app.capabilities.craftMode
        }
    }

    /// Why a switch's last change did not save (shown under it until the next try).
    private(set) var switchErrors: [Switch: String] = [:]

    func switchError(_ setting: Switch) -> String? { switchErrors[setting] }

    /// `PUT /api/dashboard/user {field: on}`, as the select sent it. The switch is
    /// disabled while it saves and shows the saved value: the answer replaces the
    /// user, and a refusal leaves the user as it was and says why under the switch
    /// (the server's words, else `saveFailed`), as the Glean switch does.
    func saveSwitch(_ setting: Switch, on: Bool) async {
        guard on != isOn(setting), !isSaving(setting.field) else { return }
        savingFields.insert(setting.field)
        switchErrors[setting] = nil
        defer { savingFields.remove(setting.field) }
        do {
            _ = try await app.updateUser([setting.field: .bool(on)])
        } catch let error as APIError {
            switchErrors[setting] = error.userMessage(fallback: Self.saveFailed)
        } catch {
            switchErrors[setting] = Self.saveFailed
        }
    }

    // MARK: Glean (#435, web AccountPage "Glean")

    /// The Glean switch is offered inside Glean's rollout gate only
    /// (`glean_available`), as on the web.
    var showsGlean: Bool { user?.gleanAvailable == true }

    /// The switch's value: the user's own setting as the server sends it
    /// (`glean_enabled`, their choice or the default from their X data).
    var gleanOn: Bool { user?.gleanEnabled == true }

    /// Why turning Glean on or off did not save.
    var gleanError: String?

    /// The web's helper text under the Glean row.
    static let gleanHelper = "When you ask, Loore reads the day's tweets in the Community Archive "
        + "against what you said and shows you the few worth your time. "
        + "With Glean off, Loore shows no Glean card or button."

    /// The web's helper text in the Glean panel, above "What Glean reads": an
    /// account may glean News only, so the text names the sources, not the tweets.
    static let gleanSourcesHelper = "When you ask, Loore reads the sources below against what you said "
        + "and shows you the few items worth your time. "
        + "With Glean off, Loore shows no Glean card or button."

    static let gleanSaveFailed = saveFailed

    /// The Glean switch or a source switch is saving: every Glean switch waits, so
    /// an earlier answer cannot undo a later change.
    var gleanSaving: Bool { isSaving("glean_enabled") || isSaving("glean_sources") }

    /// `PUT /api/dashboard/user {glean_enabled}`, saved on change as the source
    /// switches are. The answer replaces the user, so the home cards, the Glean
    /// buttons and menu entries, Voice and "What Glean reads" follow at once. A
    /// refusal shows the server's words and the switch keeps the saved value.
    func saveGlean(on: Bool) async {
        guard showsGlean, on != gleanOn, !gleanSaving else { return }
        savingFields.insert("glean_enabled")
        gleanError = nil
        gleanSourcesError = nil
        defer { savingFields.remove("glean_enabled") }
        do {
            _ = try await app.updateUser(["glean_enabled": .bool(on)])
        } catch let error as APIError {
            gleanError = error.userMessage(fallback: Self.gleanSaveFailed)
        } catch {
            gleanError = Self.gleanSaveFailed
        }
    }

    // MARK: What Glean reads (NEWS_GLEAN_V1, web AccountPage)

    /// A switch per source, in the server's order; only inside the experiment
    /// (the server sends `glean_source_choices` there) and while Glean is on. A
    /// source the app does not know gets no switch.
    var gleanSourceChoices: [GleanSourceChoice]? {
        let known = allGleanSourceChoices?.filter { GleanSources.order.contains($0.key) } ?? []
        return known.isEmpty ? nil : known
    }

    /// Every source the server listed, those the app does not know included: a
    /// save sends all the ticked ones, so it never switches off a source the app
    /// cannot show, and the last-source lock counts them as the server does.
    private var allGleanSourceChoices: [GleanSourceChoice]? {
        guard let user, user.gleanEnabled, let choices = user.gleanSourceChoices else { return nil }
        let keyed = choices.filter { !$0.key.isEmpty }
        return keyed.isEmpty ? nil : keyed
    }

    /// Whether `choice`'s switch is locked on (`isLastSource` over every listed source).
    func isLastGleanSource(_ choice: GleanSourceChoice) -> Bool {
        Self.isLastSource(choice, in: allGleanSourceChoices ?? [])
    }

    /// Why a choice did not save (the server refuses a list that leaves no source on).
    var gleanSourcesError: String?

    /// The web's words; the Glean switch is just above the list.
    static let lastGleanSourceHint = "At least one source stays on while Glean is on. "
        + "To stop gleaning, turn Glean off."

    /// The sources that stay on when `key` is switched `on` or off (what is sent).
    static func tickedSources(_ choices: [GleanSourceChoice], switching key: String, on: Bool) -> [String] {
        choices.filter { $0.key == key ? on : $0.ticked }.map(\.key)
    }

    /// The last source Loore can offer that is on stays on while Glean is on: Glean
    /// with nothing to glean is Glean off (the server's rule, `parse_ticked`).
    static func isLastSource(_ choice: GleanSourceChoice, in choices: [GleanSourceChoice]) -> Bool {
        choice.ticked && choice.available && choices.filter { $0.ticked && $0.available }.count == 1
    }

    /// `PUT /api/dashboard/user {glean_sources: [...]}`; the answer replaces the
    /// user, so every Glean control follows. A refusal shows the server's words.
    func saveGleanSources(switching key: String, on: Bool) async {
        guard let choices = allGleanSourceChoices, !gleanSaving else { return }
        let ticked = Self.tickedSources(choices, switching: key, on: on)
        savingFields.insert("glean_sources")
        gleanSourcesError = nil
        gleanError = nil
        defer { savingFields.remove("glean_sources") }
        do {
            _ = try await app.updateUser(["glean_sources": .array(ticked.map(JSONValue.string))])
        } catch let error as APIError {
            gleanSourcesError = error.userMessage(fallback: Self.gleanSaveFailed)
        } catch {
            gleanSourcesError = Self.gleanSaveFailed
        }
    }

    // MARK: Fill your account from your tweets (#662, A.202)

    /// Set when a change of the answer did not save: a no that did not reach the
    /// server must not look given (web `AccountPage` `tweetSeedError`).
    var tweetSeedError: String?

    /// Where the question applies (web `showsTweetSeed`): the card asks X sign-ins,
    /// an account Loore pre-filled holds tweets, and an answer can always be changed.
    var showsTweetSeed: Bool {
        guard let user else { return false }
        return user.twitterLogin || user.prefilledHandle != nil || user.prefillConsent != nil
    }

    /// `PUT /api/dashboard/user {prefill_consent}`, "yes" or "no".
    func saveTweetSeed(_ answer: PrefillConsent) async {
        savingFields.insert("prefill_consent")
        tweetSeedError = nil
        defer { savingFields.remove("prefill_consent") }
        do {
            _ = try await app.updateUser(["prefill_consent": .string(answer.rawString)])
        } catch {
            tweetSeedError = "Couldn't save your answer. Please try again."
        }
    }

    /// The handle the tweets come from (web `tweetSeedHandle`).
    static func tweetSeedHandle(_ user: CurrentUser) -> String {
        user.prefilledHandle ?? user.twitterHandle ?? user.username
    }

    /// What each answer does and what stays (web `tweetSeedHelp`; change the words of
    /// both together). A no: no pre-fill runs, and every AI read of the writing as a
    /// whole leaves the pre-filled tweets out (backend `withheld_prefill_clauses`).
    static func tweetSeedHelp(_ user: CurrentUser) -> String {
        let text = "With Yes, Loore fills your account with your public tweets as @\(tweetSeedHandle(user)) "
            + "from the Community Archive, as private entries that no other user can read, and "
            + "drafts your profile from them. With No, it brings in no more of them and leaves the ones it "
            + "brought in out whenever it reads through your writing. What it already "
            + "made stays: those tweets, which you can delete, and your profile and "
            + "intentions, which Loore keeps using in replies and Glean until you edit them."
        return user.prefillConsent == nil ? text + " Until you answer, Loore may still bring them in." : text
    }

    /// The card's line after "Not now" (web `tweetSeedNoted`); nil after a Yes, which
    /// the card follows with "Preparing your starting point…". A no on an account Loore
    /// already pre-filled does not leave a blank page: what was made stays.
    static func tweetSeedNoted(_ user: CurrentUser, answer: PrefillConsent) -> String? {
        if answer == .yes { return nil }
        if user.prefilledHandle != nil {
            return "Noted. Loore brings in no more of your tweets and leaves the ones it brought in out whenever it reads through your writing. Your profile and intentions stay, and Loore keeps using them until you edit them. You can change this on your Account page."
        }
        return "Noted. You can fill your account from your tweets later, on your Account page."
    }
}
