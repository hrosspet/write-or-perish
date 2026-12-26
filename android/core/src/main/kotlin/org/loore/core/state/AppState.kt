package org.loore.core.state

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.async
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.auth.AuthService
import org.loore.core.feature.AccountDefaults
import org.loore.core.json.bool
import org.loore.core.json.int
import org.loore.core.json.list
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.nav.AppRoute
import org.loore.core.nav.Router
import org.loore.core.nav.RouterSnapshot
import org.loore.core.nav.restore
import org.loore.core.model.AccountDeletion
import org.loore.core.model.CurrentUser
import org.loore.core.model.DashboardResponse
import org.loore.core.model.DeletedAccount
import org.loore.core.model.UpdatesPayload
import org.loore.core.model.UserCapabilities
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiEvent
import org.loore.core.net.ApiPath
import org.loore.core.text.SpendCap
import org.loore.core.text.TermsText
import java.time.Instant
import java.time.ZoneId

/** Where the app is in its sign-in life (port of `AppState.Phase`). */
sealed interface Phase {
    /** Restoring cookies and loading the user. */
    data object Launching : Phase
    data object SignedOut : Phase
    data object SignedIn : Phase
    /** Cookies exist but the backend could not be reached (or answered 5xx). */
    data class Unreachable(val message: String) : Phase
    /** A sign-in reached an account in its deletion grace period (#269). */
    data object RestoreOffer : Phase
    /** The user's own deletion was just scheduled; [deleteOn] is the day. */
    data class AccountDeleted(val deleteOn: Instant?) : Phase
}

/** The top-level screen for a phase and user (`RootView.content`). */
enum class RootScreen {
    LAUNCH, SIGN_IN, UNREACHABLE, RESTORE_OFFER, ACCOUNT_DELETED, FREE_PERIOD_START, NO_SUBSCRIPTION, STEP_BEFORE_HOME, TABS,
    ACCOUNT_NOT_ACTIVE, WAITLIST,
}

/** A page that shows saved content it loaded (a thread, an errand, a saved reference): closed after the content is deleted or restored. */
fun showsSavedContent(route: org.loore.core.nav.AppRoute): Boolean =
    route is org.loore.core.nav.AppRoute.Thread || route is org.loore.core.nav.AppRoute.Errand ||
        route is org.loore.core.nav.AppRoute.Reference

object Gates {
    /**
     * Signed in: (1) approved, offered a free period not started → the screen
     * that starts it (#849; before the not-let-in check: such an account is in
     * the subscription state "none" too, but its letter and first reflection
     * stay open); (2) approved, not let in and no recording under way → No
     * subscription; (3) approved, a person without an invitation whose period
     * runs and about whose public tweets there is something to ask or to wait
     * for → that step (PR 918), then Home, which asks their first question;
     * (4) approved → the tabs; (5) blocked → Account not active; (6)
     * otherwise → Waitlist.
     */
    fun rootScreen(phase: Phase, user: CurrentUser?, recordingInProgress: Boolean = false): RootScreen = when (phase) {
        Phase.Launching -> RootScreen.LAUNCH
        Phase.SignedOut -> RootScreen.SIGN_IN
        is Phase.Unreachable -> RootScreen.UNREACHABLE
        Phase.RestoreOffer -> RootScreen.RESTORE_OFFER
        is Phase.AccountDeleted -> RootScreen.ACCOUNT_DELETED
        Phase.SignedIn -> when {
            user != null && user.approved && user.freePeriodNotStarted -> RootScreen.FREE_PERIOD_START
            user != null && user.approved && user.notLetIn && !recordingInProgress -> RootScreen.NO_SUBSCRIPTION
            user != null && user.approved && user.stepBeforeHome -> RootScreen.STEP_BEFORE_HOME
            user != null && user.approved -> RootScreen.TABS
            user != null && user.accountBlocked -> RootScreen.ACCOUNT_NOT_ACTIVE
            else -> RootScreen.WAITLIST
        }
    }

    /**
     * A recording in progress (the iPhone's `AudioCenter.recordingInProgress`,
     * #438): a Voice turn from its recording to its transcript, or a dictation
     * from its first chunk to its transcript. While one is, the not-let-in
     * screen waits ([rootScreen]): the server still takes that recording's
     * chunks and finalize, and the screen's going away would stop it.
     */
    fun recordingInProgress(voice: org.loore.core.voice.VoiceTurnController.State?, dictationInProgress: Boolean): Boolean =
        dictationInProgress || voice == org.loore.core.voice.VoiceTurnController.State.RECORDING ||
            voice == org.loore.core.voice.VoiceTurnController.State.STOPPING ||
            voice == org.loore.core.voice.VoiceTurnController.State.TRANSCRIBING

    /** The Terms screen covers everything while terms are out of date, except for a blocked account. */
    fun needsTerms(phase: Phase, user: CurrentUser?): Boolean =
        phase == Phase.SignedIn && user != null && !user.termsUpToDate && !user.accountBlocked
}

/**
 * The app's one shared state (port of `AppState.swift`): environment and
 * clients, the signed-in user, the phase, spend cap and payments banners,
 * toasts and cross-screen signals. Screens own their view models.
 */
class AppState(
    val api: ApiClient,
    val auth: AuthService,
    val prefs: DevicePrefs,
    private val scope: CoroutineScope,
    private val deviceZone: () -> String = { ZoneId.systemDefault().id },
    /** Clears what the platform keeps outside the jar (web view cookies and storage). */
    private val clearPlatformSession: () -> Unit = {},
    /** Debug builds: a session cookie to use instead of the stored sign-in. */
    private val debugSessionCookie: String? = null,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    val environment get() = api.environment
    val toasts = ToastCenter(scope)
    val signals = AppSignals()

    /** Follows a profile build while it runs; the Profile page shows its progress. */
    val profileWatcher = org.loore.core.feature.ProfileGenerationWatcher(scope).also { w ->
        w.showToast = { text, seconds -> toasts.show(text, seconds) }
        w.clearUserFlags = {
            _user.value = _user.value?.copy(profileGenerationTaskId = null, profileBatchPending = false, profileMergePending = false)
        }
        w.fetch = { taskId, mergeId ->
            api.get(
                ApiPath.PROFILE_PROGRESS, org.loore.core.feature.ProfileGenerationWatcher.query(taskId, mergeId), poll = true,
                read = org.loore.core.feature.ProfileProgress::from,
            )
        }
    }

    /** Whether the phone has a network; the app keeps it from the system's network callback (`NetworkStatus`). */
    val online = MutableStateFlow(true)

    private val _phase = MutableStateFlow<Phase>(Phase.Launching)
    val phase: StateFlow<Phase> = _phase.asStateFlow()

    private val _user = MutableStateFlow<CurrentUser?>(null)
    val user: StateFlow<CurrentUser?> = _user.asStateFlow()

    /** Session flag: block cost actions up front. */
    private val _spendCapped = MutableStateFlow(false)
    val spendCapped: StateFlow<Boolean> = _spendCapped.asStateFlow()

    /** The "LIMIT REACHED" banner text while it shows. */
    val spendCapBannerMessage = MutableStateFlow<String?>(null)

    /** Payments on and no AI replies on this account (#438). */
    private val _subscriptionRequired = MutableStateFlow(false)
    val subscriptionRequired: StateFlow<Boolean> = _subscriptionRequired.asStateFlow()

    /** The "REPLIES PAUSED" banner text while it shows: the server's words, no link. */
    val subscriptionBannerMessage = MutableStateFlow<String?>(null)

    /** Where the pasted sign-in link pointed, opened once the user can see the app. */
    @Volatile
    var pendingLandingPath: String? = null
        private set

    /** Tabs, their stacks and the web page to show. */
    val router = Router()

    /** The automatic replies the app has asked for itself, one per press of Send (#1008). */
    val askOnce = AskOnce()

    /** Unread dev updates for the Updates sheet (fetched once per launch). */
    val pendingUpdates = MutableStateFlow<UpdatesPayload?>(null)
    private var updatesFetched = false

    /**
     * The sheet holds changelog sections asked for before the terms (A.226):
     * it shows over the Terms screen, which is there when it closes.
     */
    val updatesBeforeTerms = MutableStateFlow(false)
    private var changelogBeforeTermsFetched = false

    /** Sections shown before the terms this launch: the ask after them leaves them out. */
    @Volatile
    private var changelogShownBeforeTerms: Set<String> = emptySet()

    /** Debug builds: do not fetch the updates at launch (screenshots). */
    @Volatile
    var skipUpdates = false

    /**
     * A link shared into the app from another app, for References to open
     * "Save a reference" with it filled in; References takes it once.
     */
    val sharedLink = MutableStateFlow<String?>(null)

    /** A shared link that arrived before the person could see the app (signed out, a gate): opened once they can. */
    @Volatile
    private var pendingSharedLink: String? = null

    /** Debug builds: a route to open once the user can see the app (`loore.route`). */
    @Volatile
    var launchRoute: String? = null

    /**
     * The stacks the Activity saved before Android ended the process (§3.1):
     * brought back when the same account loads and can see the app; otherwise
     * dropped. Set before [start].
     */
    @Volatile
    var stacksBeforeProcessEnded: RouterSnapshot? = null

    private var timezoneJob: Job? = null

    init {
        api.signIn = { signIns }
        api.eventHandler = { event, asked -> scope.launch { handle(event, asked) } }
    }

    // Derived state

    val capabilities: UserCapabilities
        get() = _user.value?.let { UserCapabilities.of(it, prefs.bool(PrefKey.CRAFT_MODE) ?: false) } ?: UserCapabilities()

    val isApproved: Boolean get() = _user.value?.approved == true
    val needsTerms: Boolean get() = Gates.needsTerms(_phase.value, _user.value)

    // Launch

    /** Restores the sign-in and loads the user. Called once at launch. */
    suspend fun start() {
        // A new entry's last privacy and AI usage, kept by earlier versions, go (Peter, 2026-12-14).
        DeviceChoices.clearRetired(prefs)
        auth.startObservingCookies()
        if (debugSessionCookie != null) auth.injectSessionCookie(debugSessionCookie) else auth.restoreStoredCookies()
        if (!auth.hasAuthCookies) {
            DeviceChoices.signedOutAtLaunch(prefs)
            stacksBeforeProcessEnded = null
            _phase.value = Phase.SignedOut
            return
        }
        loadUser()
    }

    /** `GET /api/dashboard/?profile=0`, the app's "who am I" call. */
    suspend fun loadUser() {
        val signIn = signIns
        try {
            askForUser()?.let { didLoad(it.whole) }
        } catch (e: ApiError) {
            if (signIn != signIns) return
            if (e is ApiError.Unauthorized) {
                signOutLocally(e.deleted)
            } else if (_phase.value != Phase.SignedIn) {
                _phase.value = Phase.Unreachable(
                    if (e.isOffline) "Couldn't reach Loore. Check your connection."
                    else "Loore didn't answer as expected. Please try again in a moment.",
                )
            }
        }
    }

    /** Applies a fresh user and runs the once-per-launch steps. */
    fun didLoad(newUser: CurrentUser) {
        // Before any form reads them: remembered choices stay with their account.
        DeviceChoices.signedIn(newUser.id, prefs)
        unsentTexts?.signedIn(newUser.id)
        _user.value = newUser
        _phase.value = Phase.SignedIn
        // Waiting for approval, the account cannot open the page its link pointed to (#704).
        if (!newUser.approved) pendingLandingPath = null
        newUser.craftMode?.let { prefs.setBool(PrefKey.CRAFT_MODE, it) }
        recordingHooks?.signedIn(newUser.id)
        if (newUser.spendBlocked) _spendCapped.value = true
        SpendCap.liftsWithPayment = newUser.spendBlocked && newUser.spendCapLiftsWithPayment
        // The day the limit resets, for the texts the app writes itself.
        SpendCap.liftsOn = if (newUser.spendBlocked) newUser.spendCapLiftsOn else null
        // A free period's ceiling: the server's sentence (web `markSpendBlocked`).
        SpendCap.freePeriodMessage = if (newUser.spendBlocked) newUser.freePeriodCapMessage else null
        applyPayments(newUser)
        if (newUser.approved && !newUser.notLetIn) profileWatcher.userLoaded(newUser)
        syncTimezoneIfNeeded()
        fetchUpdatesIfNeeded()
        restoreStacksIfReady(newUser)
        openLandingIfReady()
    }

    /** The saved stacks come back for the account that left them, once it can see the app; any other case drops them. */
    private fun restoreStacksIfReady(user: CurrentUser) {
        val saved = stacksBeforeProcessEnded ?: return
        stacksBeforeProcessEnded = null
        if (saved.userId != user.id || !user.approved || user.notLetIn || !user.termsUpToDate) return
        if (launchRoute != null || pendingLandingPath != null || pendingSharedLink != null) return
        router.restore(saved, environment, capabilities.showsCommons)
    }

    /** Replaces the user after `PUT /api/dashboard/user`. */
    fun replaceUser(newUser: CurrentUser) {
        _user.value = newUser
        newUser.craftMode?.let { prefs.setBool(PrefKey.CRAFT_MODE, it) }
        applyPayments(newUser)
    }

    private fun applyPayments(newUser: CurrentUser) {
        ApiError.paymentsEnabled = newUser.paymentsEnabled
        _subscriptionRequired.value = newUser.aiRepliesPaused
        if (newUser.paymentFailed && subscriptionBannerMessage.value == null) {
            subscriptionBannerMessage.value = PAYMENT_FAILED_MESSAGE
        }
    }

    /**
     * First letters (#849): "Start the N days", in the dialog or on the screen,
     * `POST /api/free-period/start` with a JSON body, then the user read
     * again, so the root screen opens the app. A 409 (no period to start:
     * closed, ended, or access of the account's own) reads the user again
     * too, which shows where the account stands. Throws any other failure.
     */
    suspend fun startFreePeriod() {
        try {
            api.post(ApiPath.FREE_PERIOD_START, buildJsonObject { }) { }
        } catch (e: ApiError) {
            if (e.status != 409) throw e
        }
        // Before the user is read again: Home shows with it.
        if (_user.value?.freePeriod?.uninvited == true) landsOnHomeAfterStart()
        loadUser()
    }

    /**
     * Home is the one a person without an invitation lands on right after the
     * start (the web's `AFTER_START`): the empty-account notice does not open
     * over it.
     */
    private var homeAfterStart = false

    fun landsOnHomeAfterStart() {
        homeAfterStart = true
    }

    /** Whether this Home is that one, asked once; the next visit is an ordinary one. */
    fun takeHomeAfterStart(): Boolean = homeAfterStart.also { homeAfterStart = false }

    /**
     * Home's Voice and Text for a person without an invitation who has written
     * nothing (web `hooks/useFirstQuestion.js`, the iPhone's
     * `openFirstQuestion`): `POST /api/free-period/reflection` with `{mode}`
     * makes the thread whose first message is the question Loore prepares for
     * them, with no model call, or finds the one made before, and the app
     * opens it where the server says: Voice plays the question as any reply
     * and then waits at the record button (without its audio, at the record
     * button at once), Text is the thread with its reply form. Throws a
     * refusal (No AI, the period not running) for Home to say.
     */
    suspend fun openFirstQuestion(byVoice: Boolean) {
        val signIn = signIns
        val thread = api.post(
            ApiPath.FREE_PERIOD_REFLECTION,
            buildJsonObject { put("mode", if (byVoice) "voice" else "text") },
            org.loore.core.model.FirstQuestionThread::from,
        )
        if (signIn != signIns) return
        applyFreePeriod(thread.freePeriod)
        val path = if (byVoice) thread.voicePath else thread.textPath
        val route = path?.let { AppRoute.parse(it, environment) } ?: thread.questionNodeId?.let { AppRoute.Thread(it) }
        if (route != null) open(route)
    }

    /**
     * The person just wrote an entry (Voice or Text): Home no longer asks a
     * person without an invitation their first question (web
     * `markHasOwnEntries`). Set here rather than read from the server again.
     */
    fun markHasOwnEntries() {
        val user = _user.value ?: return
        if (user.hasOwnEntries == false) _user.value = user.copy(hasOwnEntries = true)
    }

    /** The free period an answer carries replaces the user's; without one the user is read again. */
    private suspend fun applyFreePeriod(freePeriod: org.loore.core.model.FreePeriodState?) {
        val user = _user.value
        if (freePeriod != null && user != null) _user.value = user.copy(freePeriod = freePeriod) else loadUser()
    }

    /**
     * An answer that sets the user or a part of it counts only for the sign-in that asked for it: [take] doesn't get
     * one that comes after that has ended, also when the same account has signed in again.
     */
    suspend fun <T> forThisSignIn(ask: suspend () -> T, take: (T) -> Unit): T {
        val signIn = signIns
        return ask().also { if (signIn == signIns) take(it) }
    }

    /** How often the user was asked for, whether the newest answer is on its way, and when the last one that counted was asked for. */
    private var usersAsked = 0
    private var isUserUnderWay = false
    private var accountReadAt: Long? = null

    /** An answer about the user. It [counts] if no newer one was asked for and nothing was changed here meanwhile. */
    private inner class UserAnswer(val user: CurrentUser, val isNewest: Boolean, val counts: Boolean) {
        /** For a reading that takes all of it whenever it comes: the account's defaults stay as they are here if it doesn't count. */
        val whole: CurrentUser
            get() = _user.value?.takeIf { !counts && it.id == user.id }
                ?.let { user.copy(defaultPrivacyLevel = it.defaultPrivacyLevel, defaultAIUsage = it.defaultAIUsage) } ?: user
    }

    /** Null when the sign-in that asked has ended meanwhile. */
    private suspend fun askForUser(): UserAnswer? {
        val signIn = signIns
        val number = ++usersAsked
        val before = _user.value
        val at = clock()
        isUserUnderWay = true
        val user = try {
            api.get(ApiPath.DASHBOARD, listOf("profile" to "0"), read = DashboardResponse::from).user
        } finally {
            if (number == usersAsked) isUserUnderWay = false
        }
        if (signIn != signIns) return null
        val isNewest = number == usersAsked
        // Every change makes another object, also one that is taken back.
        val counts = isNewest && _user.value === before
        if (counts) accountReadAt = at
        return UserAnswer(user, isNewest, counts)
    }

    /**
     * The user as the account has it now; null for an answer that doesn't count. One that was asked for before
     * something was changed here can be older than that: then it is asked for once more.
     */
    private suspend fun readUserAgain(): CurrentUser? {
        val signIn = signIns
        while (_phase.value == Phase.SignedIn && _user.value != null && signIn == signIns) {
            val answer = try {
                askForUser()
            } catch (_: ApiError) {
                null
            } ?: return null
            if (!answer.isNewest || answer.user.id != _user.value?.id) return null
            if (answer.counts) return answer.user
        }
        return null
    }

    /**
     * The app is in front again, or its connection is back: the account may have changed on another device. It is
     * always read, also while an earlier request hangs; with payments on the user as a whole.
     */
    suspend fun refreshOnReturn() {
        if (_user.value?.paymentsEnabled == true) refreshPayments() else readAccountDefaults()
    }

    /**
     * A new entry's form or Voice opens: the account's defaults are read again, not while an answer is on its way,
     * nor within [AccountDefaults.READ_EVERY_MS] of the last reading that succeeded.
     */
    suspend fun refreshAccountDefaults() {
        if (!isUserUnderWay && AccountDefaults.isDue(accountReadAt, clock())) readAccountDefaults()
    }

    /**
     * Default privacy and Default AI usage as the account has them now: they may have changed on another device
     * (A.254). Nothing waits for the answer. Only the two are taken from it, so no screen changes under the person
     * for another reason. A failure changes nothing.
     */
    private suspend fun readAccountDefaults() {
        val fresh = readUserAgain() ?: return
        _user.value = _user.value?.copy(defaultPrivacyLevel = fresh.defaultPrivacyLevel, defaultAIUsage = fresh.defaultAIUsage)
    }

    /** Payments on: read the user again (the app is in front again, or a reply was refused). */
    suspend fun refreshPayments() {
        if (_user.value?.paymentsEnabled != true) return
        val fresh = readUserAgain() ?: return
        replaceUser(fresh)
        if (!fresh.aiRepliesPaused) subscriptionBannerMessage.value = null
    }

    /** `PATCH /api/dashboard/timezone` when the device zone differs (approved users only). */
    private fun syncTimezoneIfNeeded() {
        val user = _user.value ?: return
        if (!user.approved) return
        val zone = deviceZone()
        if (zone == user.timezone || timezoneJob?.isActive == true) return
        timezoneJob = scope.launch {
            try {
                val answer = api.patch(ApiPath.TIMEZONE, buildJsonObject { put("timezone", zone) }) {
                    it.string("timezone")
                }
                if (answer != null) _user.value = _user.value?.copy(timezone = answer)
            } catch (_: ApiError) {
                // Non-fatal.
            }
        }
    }

    /**
     * Once per launch, when approved, let in and the terms are current: `GET /api/updates`.
     * Before the terms, the changelog only ([fetchChangelogBeforeTerms]).
     */
    fun fetchUpdatesIfNeeded() {
        val user = _user.value ?: return
        if (!user.approved || user.notLetIn || updatesFetched || skipUpdates) return
        if (!user.termsUpToDate) {
            fetchChangelogBeforeTerms(user)
            return
        }
        updatesFetched = true
        scope.launch {
            val fetched = try {
                api.get(ApiPath.UPDATES, read = UpdatesPayload::from)
            } catch (_: ApiError) {
                return@launch
            }
            val shown = changelogShownBeforeTerms
            val payload = fetched.copy(changelog = fetched.changelog.filterNot { it.id in shown })
            if (!payload.isEmpty) {
                updatesBeforeTerms.value = false
                pendingUpdates.value = payload
            }
        }
    }

    /**
     * Before the terms (A.226; Peter, 2026-12-21; the web's `useSessionUpdates`):
     * once per launch, the unread changelog sections, shown in the Updates sheet
     * over the Terms screen, so an announcement that explains new terms comes
     * first. Only the changelog: notifications and polls wait for the terms (a
     * poll's "Draft with AI" is a model call). Not for a blocked account.
     */
    private fun fetchChangelogBeforeTerms(user: CurrentUser) {
        if (user.accountBlocked || changelogBeforeTermsFetched) return
        changelogBeforeTermsFetched = true
        scope.launch {
            val fetched = try {
                api.get(ApiPath.UPDATES, read = UpdatesPayload::from)
            } catch (_: ApiError) {
                return@launch
            }
            // Accepted meanwhile: the ask after the terms has everything.
            if (!needsTerms || updatesFetched || fetched.changelog.isEmpty()) return@launch
            changelogShownBeforeTerms = fetched.changelog.map { it.id }.toSet()
            updatesBeforeTerms.value = true
            pendingUpdates.value = UpdatesPayload(changelog = fetched.changelog)
        }
    }

    /** The Updates sheet closed, however: before the terms, the Terms screen is what is left. */
    fun updatesClosed() {
        pendingUpdates.value = null
        updatesBeforeTerms.value = false
    }

    private fun openLandingIfReady() {
        val user = _user.value ?: return
        if (!user.approved || !user.termsUpToDate) return
        launchRoute?.let { path ->
            launchRoute = null
            AppRoute.parse(path, environment)?.let(::open)
        }
        pendingSharedLink?.let { link ->
            pendingSharedLink = null
            sharedLink.value = link
            open(AppRoute.References())
        }
        val path = pendingLandingPath ?: return
        pendingLandingPath = null
        AppRoute.parse(path, environment)?.let(::open)
    }

    /**
     * Text shared into the app from another app (`ACTION_SEND`): its link
     * opens References with "Save a reference" filled in, now or, signed
     * out, after the sign-in. Without a link it says so and opens nothing.
     */
    fun receiveShare(text: String?, subject: String?) {
        val link = org.loore.core.feature.SharedLink.from(text, subject)
        if (link == null) {
            toasts.show(org.loore.core.feature.SharedLink.NO_LINK, 6.0)
            return
        }
        pendingSharedLink = link
        openLandingIfReady()
    }

    // Navigation

    fun open(route: AppRoute) {
        if (route is AppRoute.WebPage && _phase.value == Phase.SignedIn && isApproved) {
            val permalink = AppRoute.permalink(route.path)
            if (permalink != null) {
                openPermalink(permalink.first, permalink.second, route.path)
                return
            }
        }
        // A link to a call opens Voice, in the same thread, where live calls are off (the web's `CallPage`).
        val shown = if (route is AppRoute.Call && !capabilities.liveCall) AppRoute.Voice(route.nodeId) else route
        router.open(shown, environment, capabilities.showsCommons)
    }

    /**
     * `/@username/slug`: a signed-in member gets the thread of the resolved
     * node; anything that does not resolve opens the public page instead.
     */
    private fun openPermalink(username: String, slug: String, path: String) {
        scope.launch {
            val nodeId = try {
                api.get(ApiPath.commonsPermalink(username, slug)) { it.int("node_id") }
            } catch (_: ApiError) {
                null
            }
            val route: AppRoute = nodeId?.let { AppRoute.Thread(it) } ?: AppRoute.WebPage(path)
            router.open(route, environment, capabilities.showsCommons)
        }
    }

    /** A tapped link: false for links the caller should leave to the system. */
    fun openLink(link: String): Boolean {
        val route = AppRoute.parse(link, environment) ?: return false
        open(route)
        return true
    }

    // Terms

    /**
     * `POST /api/terms/accept {"version": <the version shown>}` (#440); then
     * the terms are current. When the server's Terms are newer than the ones
     * this build bundles, it records nothing and answers 409
     * `terms_version_mismatch` ([org.loore.core.text.TermsAcceptance.isOutdated]). The user is then
     * read again (PR 883, the iPhone's): the server offers what it could not
     * before the terms (an account without an invitation is offered its free
     * period only once they are accepted, so the first who-am-I had none and
     * the not-let-in screen would stay until the next launch).
     */
    suspend fun acceptTerms() {
        val signIn = signIns
        api.post(ApiPath.TERMS_ACCEPT, buildJsonObject { put("version", TermsText.VERSION) }) { it }
        if (signIn != signIns) return
        _user.value = _user.value?.copy(termsUpToDate = true)
        fetchUpdatesIfNeeded()
        openLandingIfReady()
        loadUser()
    }

    // Account

    /** `PUT /api/dashboard/user` with only the changed fields; replaces the user. */
    suspend fun updateUser(fields: JsonObject): CurrentUser = forThisSignIn(
        { api.put(ApiPath.USER, fields) { CurrentUser.from(it.obj("user") ?: throw IllegalArgumentException("missing user")) } },
        ::replaceUser,
    )

    /** Craft mode: flips at once, mirrors to the device, then saves to the server; a failed save keeps the local value. */
    suspend fun setCraftMode(on: Boolean) {
        prefs.setBool(PrefKey.CRAFT_MODE, on)
        _user.value = _user.value?.copy(craftMode = on)
        try {
            updateUser(buildJsonObject { put("craft_mode", on) })
        } catch (_: ApiError) {
        }
    }

    /** Restore answered: the jar holds a new sign-in; load the user as after any sign-in. */
    suspend fun restoreCompleted() {
        auth.captureCookies()
        signInCompleted()
    }

    // Sign-in and sign-out

    /**
     * After a successful link verify (or web sign-in). [landing] is the link's
     * page; `/account-restore` is not a sign-in: the restore question shows.
     */
    suspend fun signInCompleted(landing: String? = null) {
        signIns += 1
        keptToast?.let(toasts::dismiss)
        keptToast = null
        withdrawSignedOut()
        if (AccountDeletion.isRestoreLanding(landing)) {
            pendingLandingPath = null
            _phase.value = Phase.RestoreOffer
            return
        }
        pendingLandingPath = landing
        _phase.value = Phase.Launching
        updatesFetched = false
        changelogBeforeTermsFetched = false
        changelogShownBeforeTerms = emptySet()
        loadUser()
    }

    /**
     * Whether a sign-out the person asks for would delete recorded audio of
     * this account that has not reached Loore (#763; any account's when the
     * user could not be loaded, as on the iPhone). A running recording's last
     * piece has not (#768).
     */
    val signOutDeletesUnsentAudio: Boolean
        get() = recordingRunning() || recordingHooks?.holdsUnsentAudio(_user.value?.id) == true

    /** What it would delete, audio and text (A.246); null: nothing. */
    val unsentHere: UnsentHere?
        get() {
            val text = unsentTexts?.holds(_user.value?.id) == true
            return if (signOutDeletesUnsentAudio) if (text) UnsentHere.BOTH else UnsentHere.AUDIO else UnsentHere.TEXT.takeIf { text }
        }

    /**
     * The question a sign-out button asks first (#763, the iPhone's
     * `requestSignOut`): null when nothing unsent is on this phone; the
     * every-account words when the user could not be loaded; Logout's words
     * for a running recording (#768); else [words], which name what there is.
     */
    fun signOutQuestion(words: SignOutQuestion = SignOutQuestion.SIGN_OUT): SignOutQuestion? {
        val unsent = unsentHere ?: return null
        return when {
            _user.value == null -> SignOutQuestion.everyAccount(unsent)
            words != SignOutQuestion.LOG_OUT -> SignOutQuestion.signOut(unsent)
            recordingRunning() -> SignOutQuestion.whileRecording(unsent)
            else -> SignOutQuestion.logOut(unsent)
        }
    }

    /**
     * The person's own sign-out (Logout, a gate's Sign out): `GET
     * /auth/logout`, then everything local goes, with this account's recorded
     * audio and text that have not reached the server; any account's when the
     * user could not be loaded. Every button asks first ([signOutQuestion]). A
     * running recording's last piece goes first, while the session works
     * (#768). In the app's scope: leaving the screen that asked while that
     * piece is on its way does not stop the sign-out.
     */
    suspend fun signOut() {
        // Read before anything waits: a 401 meanwhile empties the user, and
        // null would mean every account's audio.
        val account = _user.value?.id
        val signIn = signIns
        scope.launch(start = CoroutineStart.UNDISPATCHED) {
            loggingOut = true
            try {
                leaveRecording()
                if (signIn != signIns) {
                    // This sign-in ended by itself during the wait (a 401). The
                    // person agreed that its account's unsent audio and text go;
                    // whoever signed in meanwhile keeps their session and theirs.
                    if (_phase.value == Phase.SignedOut) deleteUnsent(account)
                    return@launch
                }
                deleteUnsent(account)
                auth.signOut { signIn == signIns }
                if (signIn != signIns) return@launch
                clearPlatformSession()
                resetSessionState()
            } finally {
                loggingOut = false
            }
        }.join()
    }

    private fun deleteUnsent(account: Int?) {
        recordingHooks?.signedOutByPerson(account)
        unsentTexts?.signedOutByPerson(account)
    }

    /** What waits stays for the same account; a deleted account's for as long as that can be restored. */
    private fun keepUnsent(deleted: DeletedAccount?) {
        recordingHooks?.signedOutBySystem(deleted)
        unsentTexts?.signedOutBySystem(deleted)
    }

    /** The phone learned outside a sign-out that an account is deleted: what waits here for it gets the same end. */
    internal fun accountDeleted(deleted: DeletedAccount) {
        recordingHooks?.accountDeleted(deleted)
        unsentTexts?.accountDeleted(deleted)
    }

    /**
     * Raised when a sign-in ends on this phone and when one begins, so a
     * sign-out that waited sees whether it is still about the same one.
     */
    @Volatile
    private var signIns = 0

    /**
     * Sign out everywhere (A.153) was answered: the server ended every sign-in
     * of the account, this phone's too. The app forgets its session as a
     * Logout does and shows the sign-in screen; the phase changes before
     * anything waits, so answers still in flight (401s) start no second
     * sign-out. Recorded audio and text not yet on the server stay and are
     * sent when the same account signs in again, as after any sign-in the
     * server ended (the iPhone's `signedOutEverywhere`).
     */
    suspend fun signedOutEverywhere() {
        keepUnsent(null)
        resetSessionState()
        auth.clearLocalSession()
        clearPlatformSession()
    }

    /**
     * Forget everything local without calling the server (a 401, or leaving
     * the restore question). Recorded audio not yet on the server stays on the
     * phone for the next sign-in of this account (#763). That is said on the
     * sign-in screen until dismissed or signed in, and, for a recording that
     * ran or was being sent, with the sound and a notification, since the
     * person may be speaking with the screen off (A.249).
     */
    suspend fun signOutLocally(deleted: DeletedAccount? = null) {
        val signIn = signIns
        val recording = recordingRunning()
        val sending = recordingInProgress()
        val unsent = _phase.value == Phase.SignedIn && !loggingOut && signOutDeletesUnsentAudio
        keepUnsent(deleted)
        auth.clearLocalSession()
        clearPlatformSession()
        // A second 401 of the same moment: the first one's sign-out is done, and what it said stays.
        if (signIn != signIns || keptToast != null) return
        resetSessionState()
        if (!unsent) return
        keptToast = toasts.showLasting(if (recording) STOPPED_BY_SIGN_OUT else "You’ve been signed out. $KEPT_AFTER_SIGN_OUT")
        if (recording || sending) alertSignedOut()
    }

    /** The message [signOutLocally] shows until somebody signs in. */
    private var keptToast: Int? = null

    /**
     * A Logout is under way: the person knows, and has agreed that the unsent
     * audio goes, so a sign-in that ends meanwhile says nothing (A.249).
     */
    private var loggingOut = false

    /** The error sound and the notification (`LocalNotice.SIGNED_OUT`; the app's audio, A.249). */
    var alertSignedOut: () -> Unit = {}

    /** That notification goes (the app's audio). */
    var withdrawSignedOut: () -> Unit = {}

    /**
     * The person's own deletion was scheduled (`status: scheduled`): the
     * "deleted" page shows and everything local goes. Answers still on their
     * way from the old session change nothing (a 401 only acts while signed in).
     */
    suspend fun accountDeletionScheduled(deleteOn: Instant?) {
        _user.value?.id?.let { keepUnsent(DeletedAccount(it, deleteOn, restorable = true)) }
        resetSessionState(Phase.AccountDeleted(deleteOn))
        auth.clearLocalSession()
        clearPlatformSession()
    }

    /** Leaves the restore question or the "deleted" page for the sign-in screen. */
    suspend fun leaveAccountDeletionScreen() {
        if (_phase.value is Phase.AccountDeleted) {
            _phase.value = Phase.SignedOut
            return
        }
        signOutLocally()
    }

    /**
     * Raised at every sign-out: screens keep their state in view models keyed
     * by it, so the next sign-in (perhaps another account) starts fresh.
     */
    private val _session = MutableStateFlow(0)
    val session: StateFlow<Int> = _session.asStateFlow()

    private fun resetSessionState(newPhase: Phase = Phase.SignedOut) {
        _session.value += 1
        signIns += 1
        _user.value = null
        _phase.value = newPhase
        _spendCapped.value = false
        spendCapBannerMessage.value = null
        _subscriptionRequired.value = false
        subscriptionBannerMessage.value = null
        ApiError.paymentsEnabled = false
        SpendCap.liftsWithPayment = false
        SpendCap.liftsOn = null
        SpendCap.freePeriodMessage = null
        pendingLandingPath = null
        homeAfterStart = false
        // A shared link waiting behind a gate or not yet taken by References is the old account's.
        pendingSharedLink = null
        sharedLink.value = null
        stacksBeforeProcessEnded = null
        pendingUpdates.value = null
        updatesBeforeTerms.value = false
        updatesFetched = false
        changelogBeforeTermsFetched = false
        changelogShownBeforeTerms = emptySet()
        timezoneJob?.cancel()
        // The next sign-in asks for its own.
        dataDeletionRefresh = null
        gleanWaitingJob?.cancel()
        gleanWaitingJob = null
        _gleanWaiting.value = null
        profileWatcher.stop()
        router.reset()
        toasts.clear()
        onSessionReset?.invoke()
    }

    /** Screens and stores that hold per-account data (navigation, caches) reset here. */
    @Volatile
    var onSessionReset: (() -> Unit)? = null

    /**
     * The recording upload queue's part in signing in and out (design §3.12,
     * #763, #777): set by the app, absent in tests that need no audio.
     */
    @Volatile
    var recordingHooks: RecordingHooks? = null

    /** A live call whose last words are on the screen only: it signs out later, by [handle]. */
    @Volatile
    var signOutWaits: (ApiEvent) -> Boolean = { false }

    /** What the writing forms have that Loore doesn't, on this phone (A.246): set by the app, absent in tests that need none. */
    @Volatile
    var unsentTexts: UnsentTexts? = null

    // API events

    /** [asked]: the sign-in whose request was answered so. For another one it says nothing. */
    suspend fun handle(event: ApiEvent, asked: Int = signIns) {
        if (asked != signIns && event !is ApiEvent.Unauthorized) return
        when (event) {
            is ApiEvent.Unauthorized -> {
                // Signed out already, or while a sign-in is under way: what the
                // answer says about a deleted account still applies (#777).
                if (asked == signIns && _phase.value == Phase.SignedIn) {
                    if (!signOutWaits(event)) signOutLocally(event.deleted)
                } else {
                    event.deleted?.let(::accountDeleted)
                }
            }
            is ApiEvent.SpendCapped -> {
                _spendCapped.value = true
                spendCapBannerMessage.value = event.message
            }
            is ApiEvent.SubscriptionRequired -> {
                notifySubscriptionRequired(event.message)
                refreshPayments()
            }
            ApiEvent.NotLetIn -> refreshPayments()
            // First letters (#849): the user, read again, shows the screen that starts the free period.
            ApiEvent.FreePeriodNotStarted -> loadUser()
            ApiEvent.NotApproved -> loadUser()
        }
    }

    /**
     * Marks the session as capped and shows the banner, for cost actions
     * refused before they start (web `notifySpendBlocked`). An answer that
     * saved the writing but skipped the reply passes which cap it is (#438, a
     * free period's with its sentence) and the day the limit resets; a press
     * refused here passes nothing and keeps what is known.
     */
    fun notifySpendBlocked(liftsWithPayment: Boolean? = null, liftsOn: Instant? = null, freePeriodMessage: String? = null) {
        _spendCapped.value = true
        if (liftsWithPayment != null) {
            SpendCap.liftsWithPayment = liftsWithPayment
            SpendCap.freePeriodMessage = freePeriodMessage
        }
        liftsOn?.let { SpendCap.liftsOn = it }
        if (spendCapBannerMessage.value == null) spendCapBannerMessage.value = ApiError.spendCapFallbackMessage
    }

    /** Payments on, no AI replies: the flag and the banner with the server's message. */
    fun notifySubscriptionRequired(message: String? = null) {
        _subscriptionRequired.value = true
        subscriptionBannerMessage.value = message ?: subscriptionBannerMessage.value ?: ApiError.DEFAULT_SUBSCRIPTION_MESSAGE
    }

    /** The source Glean reads by default for this person: shown at once, saved, the answer taken if still current. */
    fun setGleanSource(key: String) {
        val user = _user.value ?: return
        _user.value = user.copy(gleanSource = key)
        scope.launch {
            try {
                forThisSignIn(
                    { api.put(ApiPath.USER, buildJsonObject { put("glean_source", key) }) { CurrentUser.from(it.obj("user") ?: throw IllegalArgumentException("missing user")) } },
                ) { answer -> if (_user.value?.gleanSource == key) replaceUser(answer) }
            } catch (_: ApiError) {
                // The choice stays until the user loads again.
            }
        }
    }

    /**
     * What is waiting in each of Glean's sources ("635 articles, last day"), by
     * key, from `GET /api/read/sources` (the iPhone's `gleanWaiting`): the last
     * answer, so a list opens with its lines at once. Null until the first
     * answer; a list never waits for it.
     */
    val gleanWaiting: StateFlow<Map<String, String>?> get() = _gleanWaiting.asStateFlow()
    private val _gleanWaiting = MutableStateFlow<Map<String, String>?>(null)
    private var gleanWaitingJob: Job? = null

    /**
     * Asks for the lines again: when a Glean control with a choice appears, and
     * when its list opens. One request at a time; a failed one keeps the last answer.
     */
    fun refreshGleanWaiting() {
        if (gleanWaitingJob?.isActive == true) return
        gleanWaitingJob = scope.launch {
            try {
                val rows = api.get(ApiPath.READ_SOURCES) { answer ->
                    answer.list("sources") { it.string("key", "") to it.string("waiting", "") }
                }
                _gleanWaiting.value = rows.filter { (key, line) -> key.isNotEmpty() && line.isNotEmpty() }.toMap()
            } catch (_: ApiError) {
                // The lines are extra: the list shows the names without them.
            }
        }
    }

    /** An email route's answer: the account's email, the pending address and whether its link expired. */
    fun applyEmailState(state: JsonObject) {
        val user = _user.value ?: return
        _user.value = user.copy(
            email = state.string("email"),
            pendingEmail = state.string("pending_email"),
            pendingEmailExpired = state.bool("pending_email_expired", false),
        )
    }

    /**
     * `GET /api/account/data` (the content deletion's state as the server has
     * it now): when Account opens, when the status bar shows a deletion that
     * is due or running, when the app returns to the foreground with one
     * pending, and after a refused restore. One request at a time; a failure
     * keeps the state (the iPhone's `refreshDataDeletion`).
     */
    suspend fun refreshDataDeletion() {
        dataDeletionRefresh?.let {
            it.await()
            return
        }
        if (_phase.value != Phase.SignedIn) return
        val read = scope.async {
            try {
                forThisSignIn({ api.get(ApiPath.ACCOUNT_DATA) { it } }, ::applyDataDeletion)
            } catch (e: ApiError) {
                // The state stays.
            }
            Unit
        }
        dataDeletionRefresh = read
        try {
            read.await()
        } finally {
            if (dataDeletionRefresh === read) dataDeletionRefresh = null
        }
    }

    @Volatile
    private var dataDeletionRefresh: kotlinx.coroutines.Deferred<Unit>? = null

    /** Back in the foreground with a deletion pending: it may have reached its date or finished. */
    suspend fun refreshDataDeletionIfPending() {
        if (org.loore.core.feature.DataDeletionStatus.from(_user.value?.dataDeletion)?.isPending == true) refreshDataDeletion()
    }

    /**
     * The web's `reloadUser`: after the content was hidden or restored, fields
     * of the user that describe it change too, so the user is read again. A
     * failure keeps the user as it is.
     */
    suspend fun reloadUser() {
        if (_phase.value != Phase.SignedIn) return
        val answer = try {
            askForUser()
        } catch (e: ApiError) {
            null
        } ?: return
        if (_phase.value == Phase.SignedIn && answer.user.id == _user.value?.id) replaceUser(answer.whole)
    }

    /** [reloadUser] without waiting for it. */
    fun reloadUserLater() {
        scope.launch { reloadUser() }
    }

    /** A recording in progress (the app's audio); nothing closes while one runs. */
    var recordingInProgress: () -> Boolean = { false }

    /**
     * A Voice recording or a dictation is running, paused included (the app's
     * audio): what was said since its last cut piece (up to 15 s) is on no
     * disk and no server yet (#768).
     */
    var recordingRunning: () -> Boolean = { false }

    /** Stops a running recording and sends its last pieces, for a few seconds at most (#768). */
    var leaveRecording: suspend () -> Unit = {}

    /**
     * The account's content was hidden or came back ("Delete all my content",
     * "Restore my content"): the screens that keep a list read it again, and
     * thread and saved-reference pages open in the tabs' stacks, which still
     * show what they loaded, close. The page in front stays (Account after a
     * deletion; the page whose status bar restored). Nothing closes while a
     * recording runs (the iPhone's `contentChanged`, review of PR 904).
     */
    fun contentChanged() {
        signals.postLogChanged()
        signals.postArtifactsChanged()
        signals.postTodoChanged()
        signals.postReferencesChanged()
        if (recordingInProgress()) return
        val selected = router.selectedTab.value
        for (tab in org.loore.core.nav.AppTab.entries) {
            val path = router.path(tab)
            val front = if (tab == selected) path.size - 1 else -1
            val kept = path.filterIndexed { index, route -> index == front || !showsSavedContent(route) }
            if (kept.size != path.size) router.setPath(tab, kept)
        }
    }

    /** `GET /api/account/data`'s answer: the account's `data_deletion` as the server has it now. */
    fun applyDataDeletion(status: JsonObject) {
        val user = _user.value ?: return
        _user.value = user.copy(dataDeletion = status)
    }

    /**
     * After `DELETE /api/dashboard/x` (the web's `setUser({twitter_login:false,
     * twitter_handle:null})` and its reload, for the fields the Account page
     * reads): the account no longer signs in with X, and it has an X bookmarks
     * connection only when that was kept (#494). Import's X Bookmarks card
     * reads its status again (#815).
     */
    fun markXDisconnected(bookmarkSyncKept: Boolean) {
        val user = _user.value ?: return
        fun JsonObject.with(vararg fields: Pair<String, Boolean>) = JsonObject(this + fields.map { (k, v) -> k to JsonPrimitive(v) })
        _user.value = user.copy(
            twitterLogin = false,
            twitterHandle = null,
            accountDeletion = user.accountDeletion?.with("x_sign_in" to false, "x_sign_in_revocable" to false),
            dataDeletion = user.dataDeletion?.with("x_connected" to bookmarkSyncKept),
        )
        signals.postXBookmarksChanged()
    }

    /** Debug builds: unit tests sign in a user without a server. */
    fun useForTesting(user: CurrentUser?) {
        _user.value = user
        _phase.value = if (user == null) Phase.SignedOut else Phase.SignedIn
    }

    companion object {
        const val PAYMENT_FAILED_MESSAGE = "Your last payment didn't go through, so Loore doesn't reply for now."

        /** What a sign-in that ends by itself says while audio of the account waits on this phone (A.249). */
        const val KEPT_AFTER_SIGN_OUT = "What you recorded is kept on this phone; sign in again to send it to Loore."
        const val STOPPED_BY_SIGN_OUT = "You’ve been signed out, so recording stopped here. $KEPT_AFTER_SIGN_OUT"
    }
}

/**
 * The phone's recordings, for the rest of the app: what the upload queue does
 * when the sign-in changes (the iPhone's `ChunkUploader.resumePending`,
 * `reset`, `hold`, `accountDeleted`), and what it still has of a recording
 * that waits for the person (A.247).
 */
interface RecordingHooks {
    /** An account signed in: its queued recordings upload again. */
    fun signedIn(account: Int)

    /** The person's own Logout: their account's unsent audio is deleted. */
    fun signedOutByPerson(account: Int?)

    /** A sign-out the person did not ask for: the queue is held for the same account; a deleted account's audio gets an end. */
    fun signedOutBySystem(deleted: DeletedAccount?)

    /** The phone learned that [deleted] is deleted while nobody is signed in: that account's audio gets an end. */
    fun accountDeleted(deleted: DeletedAccount) {}

    /** Whether this phone holds recorded audio of [account] not yet on the server (any account's when null, #763). */
    fun holdsUnsentAudio(account: Int?): Boolean = false

    /** This install's recording key (#388): which recordings are this phone's. */
    val deviceKey: String? get() = null

    /** Whether this phone records [sessionId], is stopping it, or sends the rest of it now: it is not offered here meanwhile. */
    fun hasInHand(sessionId: String): Boolean = false

    /** Sends what waits here of a recording nobody records here any more; true once nothing of it does. */
    suspend fun sendRest(sessionId: String): Boolean = true

    /** The person discarded the recording: its audio leaves this phone, too. */
    fun forget(sessionId: String) = Unit

    /** Returns once the server knows which recordings this phone has let go of. */
    suspend fun awaitReleases() = Unit
}
