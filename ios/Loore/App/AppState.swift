import SwiftUI
import UIKit
import Observation
import os

/// Cross-screen signals the web sends as `window` events (map A §4.4, E §0.2).
/// Screens observe the counters with `.onChange(of:)`; producers call `post`.
@MainActor
@Observable
final class AppSignals {
    enum Signal {
        /// The todo list changed (proposal applied, quick-add, edit): re-fetch before saving.
        case todoChanged
        /// An artifact was saved or reverted (`loore_artifacts_changed`).
        case artifactsChanged
        /// A profile build started (`loore_profile_started`).
        case profileGenerationStarted
        /// A node was created (new entry, reply): lists may refresh.
        case nodeCreated(Int)
        /// Nodes were deleted or a thread renamed: the Log refetches.
        case logChanged
        /// Saved references were added, edited or deleted: the References list refetches.
        case referencesChanged
        /// Disconnect X may have ended the X bookmarks connection (#815): the
        /// References page's X Bookmarks card reads its status again.
        case xBookmarksChanged
    }

    private(set) var todoChanged = 0
    private(set) var artifactsChanged = 0
    private(set) var profileGenerationStarted = 0
    private(set) var lastCreatedNodeId: Int?
    private(set) var nodeCreated = 0
    private(set) var logChanged = 0
    private(set) var referencesChanged = 0
    private(set) var xBookmarksChanged = 0

    func post(_ signal: Signal) {
        switch signal {
        case .todoChanged: todoChanged += 1
        case .artifactsChanged: artifactsChanged += 1
        case .profileGenerationStarted: profileGenerationStarted += 1
        case .nodeCreated(let id):
            lastCreatedNodeId = id
            nodeCreated += 1
        case .logChanged:
            logChanged += 1
        case .referencesChanged:
            referencesChanged += 1
        case .xBookmarksChanged:
            xBookmarksChanged += 1
        }
    }
}

/// The app's one shared state (design doc §3 "App state"): environment and
/// clients, the signed-in user, auth phase, theme, craft mode, spend cap,
/// toasts, routing and cross-screen signals. Feature screens own their view models.
@MainActor
@Observable
final class AppState {
    enum Phase: Equatable {
        /// Restoring cookies and loading the user.
        case launching
        case signedOut
        case signedIn
        /// Cookies exist but the backend could not be reached (or answered 5xx).
        case unreachable(String)
        /// A sign-in reached an account in its deletion grace period (#269): the
        /// server holds a restore question in the session, not a sign-in.
        case restoreOffer
        /// The user's own deletion was just scheduled and the server signed the
        /// account out; `deleteOn` is the day it is deleted.
        case accountDeleted(deleteOn: Date?)
    }

    private(set) var environment: AppEnvironment
    private(set) var api: APIClient
    private(set) var auth: AuthService
    private(set) var sse: SSEClient

    let router = Router()
    let theme: ThemeManager
    let toasts = ToastCenter()
    let signals = AppSignals()
    let launch: LaunchOptions
    /// Audio session, the shared queue player, the voice conversation (M3).
    let audio = AudioCenter()
    /// Settings chosen for a recording's text, on their way to its draft (A.245).
    let recordingSettings = RecordingSettings()
    /// The writing forms and what they have that Loore doesn't yet (A.246).
    let writings: Writings
    /// Node-link titles for markdown bodies (session cache, M2).
    let nodeTitles = NodeTitleStore()
    /// The ArtifactsNav bubble list (M4).
    let artifacts = ArtifactsStore()
    /// What this phone holds of errands' pages until sign-out (A.240).
    let errands = ErrandDesk()
    /// App-wide profile-generation poller (M4, web `ProfileGenerationWatcher`).
    let profileWatcher = ProfileGenerationWatcher()
    /// The share sheet's token, held while signed in (A.171).
    let shareSignIn: ShareSignIn

    private(set) var phase: Phase = .launching
    private(set) var user: CurrentUser? {
        didSet { userChanges += 1 }
    }
    /// Session flag: block cost actions up front (web `utils/spendCap` `isSpendBlocked`).
    private(set) var spendCapped = false
    /// The "LIMIT REACHED" banner text while it shows.
    var spendCapBannerMessage: String?
    /// Payments on and no AI replies on this account (#438): Voice refuses a
    /// recording up front. Set from the user and from a 402.
    private(set) var subscriptionRequired = false
    /// The "REPLIES PAUSED" banner text while it shows. The server's words;
    /// no link and no way to buy in the app.
    var subscriptionBannerMessage: String?
    /// Unread dev updates to show in the Updates sheet (fetched once per launch).
    var pendingUpdates: UpdatesPayload?
    /// The sheet holds changelog sections asked for before the terms (A.226):
    /// it shows over the Terms screen, which is there when it closes.
    private(set) var updatesBeforeTerms = false

    /// How often `user` was set, how often it was asked for, whether the newest answer is on
    /// its way, and when the last one that counted was asked for (`askForUser`).
    @ObservationIgnored private var userChanges = 0
    @ObservationIgnored private var usersAsked = 0
    @ObservationIgnored private var isUserUnderWay = false
    @ObservationIgnored private var accountReadAt: Date?
    /// The time (tests set their own).
    @ObservationIgnored var clock: () -> Date = { Date() }
    private var updatesFetched = false
    private var changelogBeforeTermsFetched = false
    /// Sections shown before the terms this launch: the ask after them leaves
    /// them out ("Later" brings one back at a later launch).
    private var changelogShownBeforeTerms: Set<String> = []
    #if DEBUG
    private var launchRouteHandled = false
    #endif
    /// Where the pasted sign-in link pointed (web `next_url`), opened once the user can see the app.
    private var pendingLandingPath: String?
    private let secureStore: SecureStore
    private let defaults: UserDefaults
    /// Whether the app's data showed an earlier run when this launch began (`InstallCheck`).
    private let earlierInstallData: Bool
    private let log = Logger(subsystem: "org.loore.app", category: "app")

    init(launch: LaunchOptions = .current,
         secureStore: SecureStore = KeychainStore(),
         defaults: UserDefaults = .standard,
         earlierInstallData: Bool? = nil,
         shareSignIn: ShareSignIn? = nil,
         unsavedTexts: UnsavedTextFiles? = nil) {
        self.launch = launch
        self.secureStore = secureStore
        self.defaults = defaults
        // The share sheet's token lives in the Keychain next to the sign-in; a
        // sign-in kept in memory (tests) gets a share sign-in that is off.
        self.shareSignIn = shareSignIn ?? (secureStore is KeychainStore
            ? ShareSignIn()
            : ShareSignIn(storage: InMemoryShareCredentialStorage(), enabled: false))
        // Read before `ChunkUploader.shared` (below) creates its folder.
        self.earlierInstallData = earlierInstallData
            ?? InstallCheck.hasEarlierData(defaults: defaults, uploadsFolder: ChunkUploader.defaultRoot)
        // On the phone's storage; in tests in memory only, unless they give a folder.
        writings = Writings(files: unsavedTexts
            ?? (secureStore is KeychainStore ? UnsavedTextFiles(UnsavedTextFiles.defaultFolder) : nil),
                            recordingSettings: recordingSettings)
        let env = AppEnvironment.resolveCurrent(launch: launch)
        environment = env
        let api = APIClient(environment: env)
        self.api = api
        auth = AuthService(api: api, vault: CookieVault(store: secureStore, environment: env))
        sse = SSEClient(api: api)
        #if DEBUG
        theme = ThemeManager(defaults: defaults, forced: launch.theme)
        #else
        theme = ThemeManager(defaults: defaults, forced: nil)
        #endif
        installEventHandler()
        APIClient.clearSharedCookieStorage()
        // The voice uploader sets the `Cookie` header itself; it reads the app's
        // in-memory jar (the default would read `HTTPCookieStorage.shared`).
        ChunkUploader.shared.cookieHeader = { [weak self] url in
            HTTPCookie.requestHeaderFields(with: self?.api.cookieStorage.cookies(for: url) ?? [])
        }
        // A recording the server refuses audio for (backend/utils/recording_limits):
        // said once, in the server's words; the audio stays on the phone.
        ChunkUploader.shared.onRefused = { [weak self] _, message in
            self?.toasts.show(message, duration: 10)
        }
        audio.attach(self)
        profileWatcher.showToast = { [weak self] text, duration in self?.toasts.show(text, duration: duration) }
        profileWatcher.clearUserFlags = { [weak self] in
            self?.user?.profileGenerationTaskId = nil
            self?.user?.profileBatchPending = false
            self?.user?.profileMergePending = false
        }
        profileWatcher.fetch = { [weak self] taskId, mergeId in
            guard let api = self?.api else { throw CancellationError() }
            return try await api.get(APIPath.profileProgress,
                                     query: ProfileGenerationWatcher.query(taskId: taskId, mergeId: mergeId),
                                     poll: true)
        }
        nodeTitles.fetch = { [weak self] ids in
            guard let api = await self?.api else { throw CancellationError() }
            let query = [URLQueryItem(name: "ids", value: ids.map(String.init).joined(separator: ","))]
            let answer: NodeTitlesResponse = try await api.get(APIPath.nodeTitles, query: query)
            return answer.titles.values
        }
    }

    // MARK: Derived state

    var capabilities: UserCapabilities {
        guard let user else { return UserCapabilities() }
        return UserCapabilities(user: user, craftModeFallback: defaults.bool(forKey: DefaultsKey.craftMode))
    }

    var isApproved: Bool { user?.approved == true }
    /// Not for an account the admin blocked (payments on, #697): it can use
    /// nothing the terms are for.
    var needsTerms: Bool { user.map { !$0.termsUpToDate && !$0.accountBlocked } ?? false }

    // MARK: Launch

    /// Restores the sign-in and loads the user. Called once from the root view.
    func start() async {
        #if DEBUG
        if launch.resetState {
            auth.vault.clear()
            for key in [DefaultsKey.theme, DefaultsKey.craftMode, DefaultsKey.homeReflectMode, DefaultsKey.homeGleanMode,
                        DefaultsKey.freePeriodNoticeDismissed] {
                defaults.removeObject(forKey: key)
            }
            // Circles: the per-thread "Don't ask again" and "AI reply: Only me" choices.
            for key in defaults.dictionaryRepresentation().keys where key.hasPrefix("loore_circle_") {
                defaults.removeObject(forKey: key)
            }
            theme.forget()
            for cookie in api.cookieStorage.cookies ?? [] { api.cookieStorage.deleteCookie(cookie) }
        }
        #endif
        // Recorded audio and unsaved text of a deleted account whose 30 days have ended (#777).
        audio.uploader.removeEnded()
        writings.removeEnded()
        // The first launch after an install forgets the sign-in an earlier install
        // left in the Keychain; an update keeps it (`InstallCheck`). Not while the
        // phone's storage is locked: UserDefaults may not be readable then, and the
        // check runs at the next launch instead.
        if UIApplication.shared.isProtectedDataAvailable {
            InstallCheck.run(defaults: defaults, store: secureStore, hasEarlierData: earlierInstallData)
        }
        // A new entry's last privacy level and AI usage, kept by earlier builds,
        // are read no more (Peter, 2026-12-14): removed, whoever is signed in.
        // After `InstallCheck`, which read them in `init`.
        DeviceChoices.removeRetired(defaults: defaults)
        auth.startObservingCookies()
        #if DEBUG
        if let cookie = launch.sessionCookie {
            auth.injectSessionCookie(cookie)
        } else {
            auth.restoreStoredCookies()
        }
        #else
        auth.restoreStoredCookies()
        #endif
        guard auth.hasAuthCookies else {
            DeviceChoices.signedOutAtLaunch(defaults: defaults)
            // No sign-in (it ended after 30 days, or this is a new install):
            // the share sheet holds none either (A.171).
            shareSignIn.forget()
            phase = .signedOut
            return
        }
        await loadUser()
    }

    /// `GET /api/dashboard/?profile=0`, the app's "who am I" call (web `UserContext`).
    /// Only `user` is read here, so the server leaves out the profile and decrypts
    /// nothing (#481); the Profile page asks for the profile itself.
    func loadUser() async {
        let signIn = signIns
        do {
            if let answer = try await askForUser() { didLoad(whole(answer)) }
        } catch _ where signIn != signIns {
            return
        } catch APIError.unauthorized(let deleted) {
            await signOutLocally(deleted: deleted)
        } catch let error as APIError {
            log.error("dashboard load failed: status \(error.status ?? -1)")
            if phase != .signedIn {
                phase = .unreachable(error.isOffline
                    ? "Couldn't reach Loore. Check your connection."
                    : "Loore didn't answer as expected. Please try again in a moment.")
            }
        } catch {
            if phase != .signedIn { phase = .unreachable("Couldn't reach Loore.") }
        }
    }

    /// Applies a fresh user object and runs the once-per-launch steps (design doc §4.5).
    func didLoad(_ newUser: CurrentUser) {
        // Before any form reads them: remembered choices stay with their account.
        DeviceChoices.signedIn(userId: newUser.id, defaults: defaults)
        let gleaned = capabilities.gleanEnabled
        user = newUser
        gleanMayHaveChanged(from: gleaned)
        phase = .signedIn
        // Waiting for approval, the account cannot open the page its
        // sign-in link pointed to: dropped, as on the web (#704).
        if !newUser.approved { pendingLandingPath = nil }
        if let craft = newUser.craftMode {
            defaults.set(craft, forKey: DefaultsKey.craftMode)
        }
        if newUser.spendBlocked { spendCapped = true }
        // Which cap it is (#438): the trial's or the free month's lifts with
        // the first payment, and the texts say so.
        SpendCap.liftsWithPayment = newUser.spendBlocked && newUser.spendCapLiftsWithPayment
        // The day it resets, for the texts the app writes itself.
        SpendCap.liftsOn = newUser.spendBlocked ? newUser.spendCapLiftsOn : nil
        // A free period's ceiling: the server's sentence (web `markSpendBlocked`).
        SpendCap.freePeriodMessage = newUser.spendBlocked ? newUser.freePeriodCapMessage : nil
        applyPayments(newUser)
        syncTimezoneIfNeeded()
        fetchUpdatesIfNeeded()
        openLaunchRouteIfReady()
        audio.didSignIn(account: newUser.id)
        writings.signedIn(account: newUser.id, api: api)
        if newUser.approved, !newUser.notLetIn { profileWatcher.userLoaded(newUser) }
        keepShareSignIn()
    }

    /// The share sheet's token for this account (A.171): asked for after a
    /// sign-in, at launch and when the app comes back, when none is held (the
    /// share sheet removes one Loore refused). Only for an account that can
    /// save: approved, not blocked, let in.
    func keepShareSignIn() {
        guard phase == .signedIn, let user, user.approved, !user.accountBlocked, !user.notLetIn else { return }
        let api = api
        let account = user.id
        let environment = environment
        Task {
            // Kept only if, when Loore answers, the app is still signed in as
            // this account on this server (a sign-out meanwhile ends it).
            await shareSignIn.ensure(api: api, account: account) { [weak self] in
                guard let self else { return false }
                return self.phase == .signedIn && self.user?.id == account
                    && self.environment == environment && self.api === api
            }
        }
    }

    /// Replaces the user after a `PUT /api/dashboard/user` (the web's `setUser(res.data.user)`).
    func replaceUser(_ newUser: CurrentUser) {
        let gleaned = capabilities.gleanEnabled
        user = newUser
        gleanMayHaveChanged(from: gleaned)
        if let craft = newUser.craftMode { defaults.set(craft, forKey: DefaultsKey.craftMode) }
        applyPayments(newUser)
    }

    /// Glean turned on or off (Account's switch, or the web's, seen at a reload):
    /// every screen reads `capabilities` and follows by itself; the lock screen of a
    /// Glean conversation is told, since it is not a view.
    private func gleanMayHaveChanged(from gleaned: Bool) {
        if capabilities.gleanEnabled != gleaned { audio.gleanSettingChanged() }
    }

    /// Payments (#438): the texts and the reply gate follow the server's state.
    private func applyPayments(_ newUser: CurrentUser) {
        APIError.paymentsEnabled = newUser.paymentsEnabled
        subscriptionRequired = newUser.aiRepliesPaused
        // A failed payment is said on load (Peter, 2026-11-12: "we should
        // inform the user"). The card is updated on the web; the app does
        // not say where.
        if newUser.paymentFailed, subscriptionBannerMessage == nil {
            subscriptionBannerMessage = Self.paymentFailedMessage
        }
    }

    static let paymentFailedMessage = "Your last payment didn't go through, so Loore doesn't reply for now."

    /// An answer that sets the user or a part of it counts only for the sign-in that asked for
    /// it: `take` doesn't get one that comes after that has ended, also when the same account
    /// has signed in again.
    @discardableResult
    func forThisSignIn<T>(_ ask: () async throws -> T, take: (T) -> Void) async rethrows -> T {
        let signIn = signIns
        let answer = try await ask()
        if signIn == signIns { take(answer) }
        return answer
    }

    /// An answer about the user. It counts if no newer one was asked for and nothing was
    /// changed here meanwhile.
    private struct UserAnswer {
        let user: CurrentUser
        let isNewest: Bool
        let counts: Bool
    }

    /// nil when the sign-in that asked has ended meanwhile.
    private func askForUser() async throws -> UserAnswer? {
        usersAsked += 1
        let (signIn, number, changes, at) = (signIns, usersAsked, userChanges, clock())
        isUserUnderWay = true
        defer { if number == usersAsked { isUserUnderWay = false } }
        let dashboard: DashboardResponse = try await api.get(
            APIPath.dashboard, query: [URLQueryItem(name: "profile", value: "0")])
        guard signIn == signIns else { return nil }
        let isNewest = number == usersAsked
        let counts = isNewest && changes == userChanges
        if counts { accountReadAt = at }
        return UserAnswer(user: dashboard.user, isNewest: isNewest, counts: counts)
    }

    /// For a reading that takes all of the answer whenever it comes: the account's defaults
    /// stay as they are here if it doesn't count.
    private func whole(_ answer: UserAnswer) -> CurrentUser {
        var fresh = answer.user
        if !answer.counts, let user, user.id == fresh.id {
            fresh.defaultPrivacyLevel = user.defaultPrivacyLevel
            fresh.defaultAIUsage = user.defaultAIUsage
        }
        return fresh
    }

    /// The user as the account has it now; nil for an answer that doesn't count. One that was
    /// asked for before something was changed here can be older than that: then it is asked for
    /// once more.
    private func readUserAgain() async -> CurrentUser? {
        let signIn = signIns
        while phase == .signedIn, user != nil, signIn == signIns {
            guard let answer = try? await askForUser(), answer.isNewest, answer.user.id == user?.id else { return nil }
            if answer.counts { return answer.user }
        }
        return nil
    }

    /// The app is in front again, or its connection is back: the account may have changed on
    /// another device. It is always read, also while an earlier request hangs; with payments
    /// on the user as a whole.
    func refreshOnReturn() async {
        if user?.paymentsEnabled == true { await refreshPayments() } else { await readAccountDefaults() }
    }

    /// A new entry's form or Voice opens: the account's defaults are read again, not while an
    /// answer is on its way, nor within `AccountDefaults.readEvery` of the last reading that
    /// succeeded.
    func refreshAccountDefaults() async {
        if !isUserUnderWay, AccountDefaults.isDue(last: accountReadAt, now: clock()) { await readAccountDefaults() }
    }

    /// Default privacy and Default AI usage as the account has them now: they may have
    /// changed on another device (A.254). Nothing waits for the answer. Only the two are
    /// taken from it, so no screen changes under the person for another reason. A failure
    /// changes nothing.
    private func readAccountDefaults() async {
        guard let fresh = await readUserAgain() else { return }
        if fresh.defaultPrivacyLevel != user?.defaultPrivacyLevel { user?.defaultPrivacyLevel = fresh.defaultPrivacyLevel }
        if fresh.defaultAIUsage != user?.defaultAIUsage { user?.defaultAIUsage = fresh.defaultAIUsage }
    }

    /// Payments (#438): read the user again when the app comes back to the
    /// foreground or a reply was refused, so a subscription started or ended
    /// on the web shows without a relaunch. Nothing while payments are off.
    func refreshPayments() async {
        guard user?.paymentsEnabled == true, let fresh = await readUserAgain() else { return }
        replaceUser(fresh)
        if !fresh.aiRepliesPaused { subscriptionBannerMessage = nil }
    }

    func applyEmailState(_ state: EmailState) {
        user?.apply(state)
    }

    /// `GET /api/account/data`, read again (the web's `setUser({...prev, data_deletion})`).
    func applyDataDeletion(_ status: DataDeletionStatus) {
        user?.dataDeletion = status
    }

    /// `GET /api/account/data` (#268): the deletion's state as the server has it
    /// now. Read when Account opens, when a page's status bar shows a deletion that
    /// is due or running, when the app comes back while one waits or runs, and
    /// after a refused restore. One request at a time; a failure keeps the state.
    func refreshDataDeletion() async {
        if let running = dataDeletionRefresh {
            await running.value
            return
        }
        guard phase == .signedIn else { return }
        let (api, signIn) = (api, signIns)
        let task = Task { [weak self] in
            let status: DataDeletionStatus? = try? await api.get(APIPath.accountData)
            guard let self, let status, signIn == self.signIns else { return }
            self.applyDataDeletion(status)
        }
        dataDeletionRefresh = task
        await task.value
        if dataDeletionRefresh == task { dataDeletionRefresh = nil }
    }

    /// The app came back to the foreground: a deletion that waits or runs may
    /// have moved on meanwhile (its date came, it finished).
    func refreshDataDeletionIfPending() async {
        guard user?.dataDeletion?.isPending == true else { return }
        await refreshDataDeletion()
    }

    /// The web's `reloadUser` (`utils/dataDeletion.js`): after the content was
    /// hidden or restored, fields of the user that describe it change too, so
    /// the user is read again. A failure keeps the user as it is (the deletion
    /// state is set already); a 401 signs out as anywhere.
    func reloadUser() async {
        guard phase == .signedIn, let answer = try? await askForUser(),
              phase == .signedIn, answer.user.id == user?.id else { return }
        replaceUser(whole(answer))
    }

    /// The account's content was hidden or came back ("Delete all my content",
    /// "Restore my content"): the screens that keep a list read it again, as
    /// every page of the web does when it opens (the web's status bar reloads
    /// the page after a restore).
    func contentChanged() {
        signals.post(.logChanged)
        signals.post(.artifactsChanged)
        signals.post(.todoChanged)
        signals.post(.referencesChanged)
        closeContentPages()
    }

    /// Thread and saved-reference pages open in the tabs' stacks still show what
    /// they loaded, and no signal reloads them: they close (a web page loads anew
    /// when it opens), so a deleted entry is not left on screen in another tab.
    /// The page in front stays (Account after a deletion; the page whose status
    /// bar restored). Nothing closes while a recording runs.
    private func closeContentPages() {
        guard !audio.recordingInProgress else { return }
        for tab in AppTab.allCases {
            let path = router.path(for: tab)
            let front = tab == router.selectedTab ? path.count - 1 : -1
            let kept = path.enumerated()
                .filter { $0.offset == front || !$0.element.showsSavedContent }
                .map { $0.element }
            if kept.count != path.count { router.setPath(kept, for: tab) }
        }
    }

    /// After `DELETE /api/dashboard/x` (the web's `setUser({twitter_login:false, twitter_handle:null})`
    /// and its `reloadUser`, for the fields the Account page reads): the account no longer signs
    /// in with X, and it has an X bookmarks connection only when that was kept (#494). The
    /// References page's X Bookmarks card reads its status again (#815).
    func markXDisconnected(bookmarkSync: DisconnectXAnswer.BookmarkSync?) {
        user?.twitterLogin = false
        user?.twitterHandle = nil
        user?.accountDeletion?.xSignIn = false
        user?.accountDeletion?.xSignInRevocable = false
        user?.dataDeletion?.xConnected = bookmarkSync == .kept
        signals.post(.xBookmarksChanged)
    }

    /// `PATCH /api/dashboard/timezone` when the device zone differs (approved users only:
    /// the route is not exempt from the approval gate).
    private func syncTimezoneIfNeeded() {
        guard let user, user.approved else { return }
        let deviceZone = TimeZone.current.identifier
        guard deviceZone != user.timezone else { return }
        let signIn = signIns
        Task {
            do {
                let answer: TimezoneResponse = try await api.patch(APIPath.timezone, json: ["timezone": .string(deviceZone)])
                if signIn == signIns { self.user?.timezone = answer.timezone }
            } catch {
                log.info("timezone sync failed (non-fatal)")
            }
        }
    }

    /// Once per launch, when approved and the terms are current: `GET /api/updates`.
    /// Before the terms, the changelog only (`fetchChangelogBeforeTerms`).
    func fetchUpdatesIfNeeded() {
        guard let user, user.approved, !user.notLetIn, !updatesFetched else { return }
        #if DEBUG
        if launch.skipUpdates { return }
        #endif
        guard user.termsUpToDate else {
            fetchChangelogBeforeTerms(user)
            return
        }
        updatesFetched = true
        Task {
            guard var payload: UpdatesPayload = try? await api.get(APIPath.updates) else { return }
            let shown = changelogShownBeforeTerms
            payload.changelog.removeAll { shown.contains($0.id) }
            if !payload.isEmpty {
                self.updatesBeforeTerms = false
                self.pendingUpdates = payload
            }
        }
    }

    /// Before the terms (A.226; Peter, 2026-12-21; the web's `useSessionUpdates`):
    /// once per launch, the unread changelog sections, shown in the Updates sheet
    /// over the Terms screen, so an announcement that explains new terms comes
    /// first. Only the changelog: notifications and polls wait for the terms (a
    /// poll's "Draft with AI" is a model call). Not for a blocked account.
    private func fetchChangelogBeforeTerms(_ user: CurrentUser) {
        guard !user.accountBlocked, !changelogBeforeTermsFetched else { return }
        changelogBeforeTermsFetched = true
        Task {
            guard let payload: UpdatesPayload = try? await api.get(APIPath.updates) else { return }
            // Accepted meanwhile: the ask after the terms has everything.
            guard self.needsTerms, !self.updatesFetched, !payload.changelog.isEmpty else { return }
            self.changelogShownBeforeTerms = Set(payload.changelog.map(\.id))
            self.updatesBeforeTerms = true
            self.pendingUpdates = UpdatesPayload(changelog: payload.changelog)
        }
    }

    /// The Updates sheet closed, however: before the terms, the Terms screen is
    /// what is left.
    func updatesClosed() {
        pendingUpdates = nil
        updatesBeforeTerms = false
    }

    private func openLaunchRouteIfReady() {
        guard let user, user.approved, user.termsUpToDate else { return }
        #if DEBUG
        if !launchRouteHandled, let path = launch.route {
            launchRouteHandled = true
            if let route = AppRoute.parse(path, environment: environment) { open(route) }
        }
        #endif
        if let path = pendingLandingPath {
            pendingLandingPath = nil
            if let route = AppRoute.parse(path, environment: environment) { open(route) }
        }
    }

    // MARK: Terms and account

    /// `POST /api/terms/accept {"version": <the version shown>}` (#440). On
    /// success the user's terms are current; an unapproved user then sees the
    /// waitlist screen. When the server's Terms are newer than the ones this
    /// build bundles, it records nothing and answers 409
    /// `terms_version_mismatch` (see `TermsAcceptance.isOutdated`). The user is
    /// then read again: the server offers what it could not before the terms
    /// (an uninvited account's free period, Peter 2026-12-11, is offered only
    /// once they are accepted, so the first who-am-I had none and the
    /// no-subscription screen would stay until the next launch).
    func acceptTerms() async throws {
        let signIn = signIns
        let _: TermsAcceptResponse = try await api.post(
            APIPath.termsAccept, json: ["version": .string(TermsText.version)])
        guard signIn == signIns else { return }
        user?.termsUpToDate = true
        fetchUpdatesIfNeeded()
        openLaunchRouteIfReady()
        await loadUser()
    }

    /// Home's Voice and Text for an uninvited person who has written nothing
    /// (web `hooks/useFirstQuestion.js`): `POST /api/free-period/reflection`
    /// with `{mode}` makes the thread whose first message is the question
    /// Loore prepares for them, with no model call, or finds the one made
    /// before, and the app opens it where the server says: Voice plays the
    /// question as any reply and then waits at the record button (without its
    /// audio, at the record button at once), Text is the thread with its reply
    /// form. Throws a refusal (No AI, the period not running) for Home to say.
    func openFirstQuestion(byVoice: Bool) async throws {
        let mode = byVoice ? "voice" : "text"
        let signIn = signIns
        let thread: FirstQuestionThread = try await api.post(
            APIPath.freePeriodReflection, json: .object(["mode": .string(mode)]))
        guard signIn == signIns else { return }
        if let freePeriod = thread.freePeriod { user?.freePeriod = freePeriod } else { await loadUser() }
        if let path = byVoice ? thread.voicePath : thread.textPath,
           let route = AppRoute.parse(path, environment: environment) {
            open(route)
        } else if let node = thread.questionNodeId {
            open(.thread(id: node, awaitLLM: nil))
        }
    }

    /// The person just wrote an entry (Voice or Text): Home no longer asks an
    /// uninvited person their first question (web `markHasOwnEntries`). Set
    /// here rather than read from the server again.
    /// - Parameter signIn: the one the entry was written in; nil: this one.
    func markHasOwnEntries(signIn: Int? = nil) {
        if signIn ?? signIns == signIns, user?.hasOwnEntries == false { user?.hasOwnEntries = true }
    }

    /// Home is the one an uninvited person lands on right after the start (the
    /// web's `AFTER_START`): the empty-account notice does not open over it.
    private var homeAfterStart = false

    func landsOnHomeAfterStart() { homeAfterStart = true }

    /// Whether this Home is that one, asked once; the next visit is an ordinary one.
    func takeHomeAfterStart() -> Bool {
        defer { homeAfterStart = false }
        return homeAfterStart
    }

    /// First letters (#849): "Start the N days", in the dialog or on the screen,
    /// `POST /api/free-period/start` with a JSON body, then the user read again,
    /// so `RootView` opens the app. A 409 (no period to start: closed, ended,
    /// or access of the account's own) reads the user again too, which shows
    /// where the account stands. Throws any other failure.
    func startFreePeriod() async throws {
        do {
            let _: FreePeriodStartResponse = try await api.post(APIPath.freePeriodStart, json: .object([:]))
        } catch let error as APIError where error.status == 409 {
            log.info("free period start refused: \(error.code ?? "", privacy: .public)")
        }
        // Before the user is read again: Home shows with it.
        if user?.freePeriod?.uninvited == true { landsOnHomeAfterStart() }
        await loadUser()
    }

    /// `PUT /api/dashboard/user` with only the changed fields; replaces the user.
    @discardableResult
    func updateUser(_ fields: [String: JSONValue]) async throws -> CurrentUser {
        let answer: UpdateUserResponse = try await forThisSignIn({ try await api.put(APIPath.user, json: .object(fields)) },
                                                                 take: { replaceUser($0.user) })
        return answer.user
    }

    /// Craft mode (web NavBar `setCraftModeValue`): flips at once, mirrors to the
    /// device, then persists to the server. A failed save keeps the local value.
    func setCraftMode(_ on: Bool) async {
        defaults.set(on, forKey: DefaultsKey.craftMode)
        user?.craftMode = on
        _ = try? await updateUser(["craft_mode": .bool(on)])
    }

    /// The source the Glean button gleans (NEWS_GLEAN_V1; web `saveGleanSource`):
    /// chosen at once on every screen, then remembered on the server, whose answer
    /// replaces the user unless another source was chosen meanwhile (the later
    /// choice wins). A failed save keeps the choice until the user loads again.
    func setGleanSource(_ key: String) {
        user?.gleanSource = key
        let (api, signIn) = (api, signIns)
        Task { [weak self] in
            let answer: UpdateUserResponse? = try? await api.put(APIPath.user, json: .object(["glean_source": .string(key)]))
            guard let self, let answer, signIn == self.signIns, self.user?.gleanSource == key else { return }
            self.replaceUser(answer.user)
        }
    }

    /// What is waiting in each of Glean's sources ("635 articles, last day"), from
    /// `GET /api/read/sources`: the last answer, kept for every Glean control in
    /// the app, so a list opens with its lines at once (web GleanSourceGroup
    /// `lastWaiting`). Nil until the first answer; a list never waits for it.
    private(set) var gleanWaiting: [String: String]?
    @ObservationIgnored private var gleanWaitingTask: Task<Void, Never>?
    /// The `GET /api/account/data` under way (`refreshDataDeletion`).
    @ObservationIgnored private var dataDeletionRefresh: Task<Void, Never>?

    /// Asks for the lines again (when a Glean control with a choice appears, and
    /// when its list opens). One request at a time; a failed one keeps the last answer.
    func refreshGleanWaiting() {
        guard gleanWaitingTask == nil else { return }
        let api = api
        gleanWaitingTask = Task { [weak self] in
            let answer: GleanSourcesAnswer? = try? await api.get(APIPath.readSources)
            // Signed out meanwhile: the reset cleared the task and the lines.
            guard let self, !Task.isCancelled else { return }
            if let answer { self.gleanWaiting = answer.lines }
            self.gleanWaitingTask = nil
        }
    }

    // MARK: Navigation

    func open(_ route: AppRoute) {
        let route = RouteDestination.shown(route, liveCall: capabilities.liveCall)
        if case .webPage(let path) = route, phase == .signedIn, isApproved,
           let permalink = AppRoute.permalink(in: path) {
            openPermalink(username: permalink.username, slug: permalink.slug, path: path)
            return
        }
        if case .voice = route, returnToRecording() { return }
        router.open(route, environment: environment, commonsAvailable: capabilities.showsCommons)
    }

    /// Voice opens where the person pressed. The one exception: while a recording runs or is
    /// paused, Voice from anywhere leads to that recording's page, over its own thread, and
    /// the page says so. False when there is no such recording.
    func returnToRecording() -> Bool {
        guard audio.hasVoiceController, audio.voice.recordingRuns, let page = audio.voice.page else { return false }
        if router.path(for: router.selectedTab).last?.voiceOpening != page {
            audio.voice.ledBack = true
            router.showVoice(page)
            if let line = VoiceView.returnLine(audio.voice) {
                UIAccessibility.post(notification: .announcement, argument: line)
            }
        }
        return true
    }

    /// `/@username/slug` (web `PermalinkRoute`): a signed-in member gets the thread
    /// view of the resolved node, as on the web; anything that does not resolve
    /// (not public, flag off, offline) opens the public page instead.
    private func openPermalink(username: String, slug: String, path: String) {
        Task {
            let target: PermalinkTarget? = try? await api.get(APIPath.commonsPermalink(username: username, slug: slug))
            let route: AppRoute = target?.nodeId.map { .thread(id: $0, awaitLLM: nil) } ?? .webPage(path: path)
            router.open(route, environment: environment, commonsAvailable: capabilities.showsCommons)
        }
    }

    /// Handles a tapped link (markdown bodies, notifications). Returns false for
    /// links the caller should leave to the system.
    @discardableResult
    func openLink(_ link: String) -> Bool {
        guard let route = AppRoute.parse(link, environment: environment) else { return false }
        open(route)
        return true
    }

    // MARK: Sign-in and sign-out

    /// After a successful magic-link verify or X web login. `landing` is the
    /// link's target page (`/welcome`, `/confirm-email?token=…`), as the web lands there.
    /// A landing on `/account-restore` is not a sign-in: the account is in its
    /// deletion grace period, and the restore question shows instead.
    func signInCompleted(landing: String? = nil) async {
        signIns += 1
        audio.signInBegan()
        if AccountDeletion.isRestoreLanding(landing) {
            pendingLandingPath = nil
            phase = .restoreOffer
            return
        }
        pendingLandingPath = landing
        phase = .launching
        updatesFetched = false
        changelogBeforeTermsFetched = false
        changelogShownBeforeTerms = []
        await loadUser()
    }

    // MARK: Account deletion (#269)

    /// The server scheduled this account's deletion and signed it out
    /// everywhere: forget the session and show when the account is deleted.
    /// The phase changes before anything waits, so answers still in flight
    /// (401s) do not start a second sign-out, and leaving the page never
    /// waits for the web data removal.
    func accountDeletionScheduled(deleteOn: Date?) async {
        // Recorded audio and text not yet on the server stay while the account
        // can be restored, and go when it no longer can (#777). Without the
        // server's date: the grace period from now, as the page says.
        let deleted = user.map { user in
            DeletedAccount(account: user.id,
                           deleteOn: deleteOn ?? AccountDeletion.dateAfter(days: user.accountDeletion?.graceDays ?? 30),
                           restorable: true)
        }
        resetSessionState(to: .accountDeleted(deleteOn: deleteOn),
                          unsentAudio: deleted.map(AudioCenter.UnsentAudio.keepUntilDeleted) ?? .keep)
        shareSignIn.forget()
        await auth.clearLocalSession()
    }

    /// `POST /api/account/restore` answered: the jar holds a new sign-in.
    /// Loads the user as after any sign-in. The server's `next` (the web's
    /// `/profile` after X) is not followed: the app opens on Reflect, as after
    /// a plain sign-in.
    func restoreCompleted() async {
        auth.captureCookies()
        await signInCompleted()
    }

    /// Leaves the restore question or the "scheduled for deletion" page for
    /// the sign-in screen. The restore offer's cookie is forgotten; after a
    /// deletion the session was already cleared.
    func leaveAccountDeletionScreen() async {
        if case .accountDeleted = phase {
            phase = .signedOut
            return
        }
        await signOutLocally()
    }

    /// Logout: `GET /auth/logout`, then forget everything local, with this
    /// account's recorded audio and text that have not reached the server (#763,
    /// A.246: a button asks first, `requestSignOut`).
    func signOut() async {
        let account = user?.id
        let signIn = signIns
        loggingOut = true
        defer { loggingOut = false }
        // A running recording's last piece goes while the session works (#768), and text not saved yet.
        async let texts: Void = writings.saveAll()
        await audio.leaveRecordingBeforeSignOut()
        await texts
        // The share sheet's token ends first, while the session still works.
        if signIn == signIns { await shareSignIn.end(api: api) }
        if signIn == signIns { await auth.signOut(while: { self.signIns == signIn }) }
        guard signIn == signIns else {
            // This sign-in ended by itself during a wait (a 401). The person
            // agreed that its account's unsent audio and text go; whoever signed
            // in meanwhile keeps their session and theirs.
            if phase == .signedOut {
                audio.uploader.reset(account: account)
                writings.reset(account: account)
            }
            return
        }
        resetSessionState(unsentAudio: .delete(account: account))
    }

    /// Raised when a sign-in ends on this phone and when one begins, so a
    /// sign-out that waited sees whether it is still about the same one.
    @ObservationIgnored private(set) var signIns = 0 { didSet { api.asks(for: signIns) } }

    /// A Logout is under way: the person knows, and has agreed that the unsent
    /// audio goes, so a sign-in that ends meanwhile says nothing (A.249).
    @ObservationIgnored private var loggingOut = false

    /// A file of the signed-in person on its way to `tmp/` (the export, an
    /// entry's audio). Nil when that sign-in ended meanwhile: the sign-out
    /// swept the temporary files before this one was there (`PrivateFiles`),
    /// so it is deleted here, and the sign-in screen reports no failure.
    func fileOfThisSignIn(_ download: () async throws -> URL) async throws -> URL? {
        let signIn = signIns
        do {
            let file = try await download()
            if signIn == signIns { return file }
            PrivateFiles.remove(file)
            return nil
        } catch {
            guard signIn == signIns else { return nil }
            throw error
        }
    }

    /// Sign out everywhere (A.153) was answered: the server ended every sign-in
    /// of the account, this phone's too, and the share sheet's tokens with them.
    /// The app forgets its session as a Logout does and shows the sign-in
    /// screen. The phase changes before anything waits, so answers still in
    /// flight (401s) do not start a second sign-out. Recorded audio and text not
    /// yet on the server stay on the phone and are sent when the same account
    /// signs in again, as after any sign-in the server ended (`signOutLocally`):
    /// the question was about other devices, not about those.
    func signedOutEverywhere() async {
        resetSessionState(unsentAudio: .keep)
        shareSignIn.forget()
        await auth.clearLocalSession()
    }

    /// Forget everything local without calling the server: the server refused
    /// the sign-in (a 401), or the person left the restore question. Recorded
    /// audio and text not yet on the server stay on the phone and are sent when
    /// the same account signs in again (#763, A.246), which is said of the audio
    /// (A.249). When the 401 said the account is deleted (`deleted`), they stay
    /// only while the account can be restored (#777).
    func signOutLocally(deleted: DeletedAccount? = nil) async {
        let signIn = signIns
        let recording = audio.isRecording
        let sending = audio.recordingInProgress
        let unsent = phase == .signedIn && !loggingOut && signOutDeletesUnsentAudio
        shareSignIn.forget()
        await auth.clearLocalSession()
        guard signIn == signIns, !audio.saysRecordingKept else {
            // A second 401 of the same moment: the first one's sign-out is done,
            // and what it said stays on the screen.
            if let deleted { accountIsDeleted(deleted) }
            return
        }
        resetSessionState(unsentAudio: deleted.map(AudioCenter.UnsentAudio.keepUntilDeleted) ?? .keep)
        if unsent { audio.sayRecordingKept(stopped: recording, alert: recording || sending) }
    }

    /// Whether Logout would delete recorded audio of this account that has not
    /// reached Loore (#763; any account's when the user could not be loaded).
    /// A running recording's last piece has not (#768).
    var signOutDeletesUnsentAudio: Bool {
        audio.isRecording || audio.uploader.holdsUnsentAudio(account: user?.id)
    }

    /// What of this account (of any, when the user could not be loaded) a sign-out would delete, as
    /// Loore doesn't have it yet.
    var unsentHere: UnsentHere? {
        let audio = signOutDeletesUnsentAudio, text = writings.holdsUnsaved(account: user?.id)
        return audio ? text ? .both : .audio : text ? .text : nil
    }

    /// What the More screen's Logout asks; nil: its plain question.
    var logoutQuestion: SignOutQuestion? {
        unsentHere.map { audio.isRecording ? .whileRecording($0) : .logOut($0) }
    }

    /// What the question on a screen is about (`signOutQuestion`).
    private(set) var signOutAsksAbout = UnsentHere.audio

    /// A sign-out button (#763): signs out at once, or, when this phone holds
    /// audio or text of the account that has not reached Loore, sets `question`
    /// so the screen asks first (`signOutQuestion`).
    /// - Returns: the sign-out when it started at once.
    @discardableResult
    func requestSignOut(question: Binding<Bool>) -> Task<Void, Never>? {
        if let unsentHere {
            signOutAsksAbout = unsentHere
            question.wrappedValue = true
            return nil
        }
        return Task { await signOut() }
    }

    private func resetSessionState(to newPhase: Phase = .signedOut, unsentAudio: AudioCenter.UnsentAudio) {
        signIns += 1
        audio.signedOut(unsentAudio: unsentAudio)
        writings.signedOut(unsentAudio)
        recordingSettings.forget()
        user = nil
        phase = newPhase
        spendCapped = false
        spendCapBannerMessage = nil
        subscriptionRequired = false
        subscriptionBannerMessage = nil
        APIError.paymentsEnabled = false
        SpendCap.liftsWithPayment = false
        SpendCap.liftsOn = nil
        SpendCap.freePeriodMessage = nil
        pendingUpdates = nil
        updatesBeforeTerms = false
        updatesFetched = false
        changelogBeforeTermsFetched = false
        changelogShownBeforeTerms = []
        gleanWaitingTask?.cancel()
        gleanWaitingTask = nil
        gleanWaiting = nil
        // The next sign-in asks for its own.
        dataDeletionRefresh = nil
        pendingLandingPath = nil
        homeAfterStart = false
        router.reset()
        toasts.clear()
        nodeTitles.reset()
        artifacts.reset()
        errands.reset()
        profileWatcher.stop()
    }

    #if DEBUG
    /// Debug environment switcher: signs out of the current backend first
    /// (design doc §2: "Switching environment signs out").
    func switchEnvironment(to env: AppEnvironment) async {
        guard env != environment else { return }
        await signOut()
        AppEnvironment.storeSelection(env)
        environment = env
        let newAPI = APIClient(environment: env)
        api = newAPI
        auth = AuthService(api: newAPI, vault: CookieVault(store: secureStore, environment: env))
        sse = SSEClient(api: newAPI)
        installEventHandler()
        auth.startObservingCookies()
        phase = .signedOut
    }
    #endif

    #if DEBUG
    /// Unit tests: route every call through a stubbed client and sign in `user`.
    func useForTesting(api: APIClient, user: CurrentUser?) {
        self.api = api
        sse = SSEClient(api: api)
        installEventHandler()
        self.user = user
        phase = user == nil ? .signedOut : .signedIn
        writings.signedIn(account: user?.id, api: api)
    }
    #endif

    // MARK: API events

    private func installEventHandler() {
        api.asks(for: signIns)
        api.setEventHandler { [weak self] event, signIn in
            Task { @MainActor in self?.handle(event, askedBy: signIn) }
        }
    }

    /// The phone learned that an account, not the one signed in here, is deleted (#777).
    func accountIsDeleted(_ deleted: DeletedAccount) {
        audio.uploader.accountDeleted(deleted)
        writings.accountDeleted(deleted)
    }

    /// - Parameter signIn: the sign-in whose request was answered so (nil: the present one). For
    ///   another one it says nothing.
    func handle(_ event: APIEvent, askedBy signIn: Int? = nil) {
        let isOfThisSignIn = signIn ?? signIns == signIns
        switch event {
        case .unauthorized(let deleted):
            guard isOfThisSignIn, phase == .signedIn else {
                // Signed out already, or while one is under way: what the
                // answer says about a deleted account still applies (#777).
                if let deleted { accountIsDeleted(deleted) }
                return
            }
            if audio.call.waitsWithSignOut(event) { return }
            Task { await signOutLocally(deleted: deleted) }
        case _ where !isOfThisSignIn: break
        case .spendCapped(let message):
            spendCapped = true
            spendCapBannerMessage = message
        case .subscriptionRequired(let message):
            notifySubscriptionRequired(message)
            // The account's state changed since it was loaded: read it again.
            Task { await refreshPayments() }
        case .notLetIn:
            // No subscription (any more): the user, read again, shows NoSubscriptionView.
            Task { await refreshPayments() }
        case .freePeriodNotStarted:
            // First letters (#849): the free period has not started; the user,
            // read again, shows FreePeriodView with its dialog.
            Task { await loadUser() }
        case .notApproved:
            // Approval changed under us: re-check, which routes to the waitlist.
            Task { await loadUser() }
        }
    }

    /// Marks the session as capped and shows the banner (web `notifySpendBlocked`),
    /// for cost actions refused before they start. An answer that saved the
    /// writing but skipped the reply passes which cap it is (#438, a free
    /// period's with its sentence) and the day it resets; a press refused
    /// here passes nothing and keeps what is known.
    func notifySpendBlocked(liftsWithPayment: Bool? = nil, liftsOn: Date? = nil, freePeriodMessage: String? = nil) {
        spendCapped = true
        if let liftsWithPayment {
            SpendCap.liftsWithPayment = liftsWithPayment
            SpendCap.freePeriodMessage = freePeriodMessage
        }
        if let liftsOn { SpendCap.liftsOn = liftsOn }
        if spendCapBannerMessage == nil { spendCapBannerMessage = APIError.spendCapFallbackMessage }
    }

    /// Payments on, no AI replies on this account (#438): sets the flag and
    /// shows the banner with the server's message (or the default one).
    func notifySubscriptionRequired(_ message: String? = nil) {
        subscriptionRequired = true
        subscriptionBannerMessage = message ?? subscriptionBannerMessage ?? APIError.defaultSubscriptionMessage
    }
}

extension AppRoute {
    /// A page that shows the account's entries or saved references as it loaded
    /// them (a thread, a reference): closed after the content is deleted or restored.
    var showsSavedContent: Bool {
        switch self {
        case .thread, .reference: return true
        default: return false
        }
    }
}
