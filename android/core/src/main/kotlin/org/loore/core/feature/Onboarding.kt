package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.json.bool
import org.loore.core.json.obj
import org.loore.core.json.string
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrefillConsent
import org.loore.core.model.PrefillOffer
import org.loore.core.model.PreparedNotice
import org.loore.core.model.StartingPoint
import org.loore.core.model.UpdatesPayload
import org.loore.core.nav.AppRoute
import org.loore.core.nav.WebPresentation
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.state.AppState
import org.loore.core.state.Gates
import org.loore.core.state.Phase

/**
 * The words of filling the account from the person's public tweets (A.202;
 * Peter, 14 December 2026; port of the iPhone's `PrefillText`, the web's
 * `utils/tweetSeed.js`). Asked only when Loore knows it has the tweets (the
 * server's `prefill_offer`), never when it found nothing.
 */
object PrefillText {
    const val HEADING = "Your public tweets are in the Community Archive"
    const val YES = "Yes, fill my account"
    const val NOT_NOW = "Not now"
    const val LATER = "You can change your answer later on your Account page."

    /** The Account page's row. */
    const val ACCOUNT_LABEL = "Fill your account from your tweets"

    /** The small progress state while Loore looks (a few seconds at most). */
    const val LOOKING = "Looking for your public tweets…"

    /**
     * After the wait, on Home until the first entry: the tweets are in and the
     * existing Batch seed drafts the profile, or the wait ended before the
     * load did, or it failed.
     */
    const val PROFILE_LATER = "Your profile is being drafted from your tweets. It will be ready later today."
    const val STILL_PREPARING = "Your starting point is still being prepared. It will appear when it is ready."
    const val FAILED_LINE = "Your starting point isn't ready yet. Something went wrong while bringing it in. " +
        "We've been alerted and will set it up for you."

    /**
     * Home, once, for an account with no entries at all: a dialog (Peter, 17
     * December 2026: "the card's text is good, but it should be a modal"), the
     * card's first sentence its title and the rest its text; together, the
     * card's words (the iPhone's `emptyNoticeTitle`, `emptyNoticeBody`).
     */
    const val EMPTY_NOTICE_TITLE = "Your Loore is new and empty."
    const val EMPTY_NOTICE_BODY = "You can bring what you have already written: an export of your ChatGPT or " +
        "Claude conversations, your X archive, or notes as Markdown, Word or PDF."
    const val EMPTY_NOTICE = EMPTY_NOTICE_TITLE + " " + EMPTY_NOTICE_BODY
    const val EMPTY_NOTICE_LINK = "Import"
    const val EMPTY_NOTICE_NOT_NOW = "Not now"

    /**
     * A prepared account whose owner got no letter (Peter, 15 December 2026:
     * "yes pls" to "one sentence shown once to such a person, saying that
     * Loore started their account from their public tweets and that they can
     * remove them on the Account page"), on Home, once (web
     * `PreparedAccountNotice`, the iPhone's `PrefillText.preparedNotice`).
     */
    private const val PREPARED_START = "Loore started your account from your public tweets"
    private const val PREPARED_REST = "so that you begin with your own words. No other user can read them. If you do " +
        "not want them, \"Delete all my content\" on the Account page removes them."
    const val PREPARED_LINK = "Account"
    const val PREPARED_DISMISS = "Got it"

    /** The sentence for what Loore drafted (web `preparedNoticeText`). */
    fun preparedNotice(notice: PreparedNotice?): String = when {
        notice != null && notice.profile && notice.intentions ->
            "$PREPARED_START and drafted a profile and a list of intentions from them, $PREPARED_REST"
        notice != null && notice.profile -> "$PREPARED_START and drafted a profile from them, $PREPARED_REST"
        else -> "$PREPARED_START, $PREPARED_REST"
    }

    private const val START = "Loore can start from them. Your tweets come into your account as private " +
        "entries that no other user can read"
    private const val ASK = "Should Loore fill your account with them?"

    /** The body for what a Yes brings in (web `prefillQuestionBody`). */
    fun body(offer: PrefillOffer?): String = when {
        offer != null && offer.kind == "bundle" && offer.profile && offer.intentions ->
            "$START, together with a profile and a list of intentions Loore has drafted from them. $ASK"
        offer != null && offer.kind == "bundle" && offer.profile ->
            "$START, together with a profile Loore has drafted from them. $ASK"
        // The tweets alone into an account that has a profile already (it holds writing of its own;
        // Peter, 2026-12-15): the import's hand-off rebuilds the profile, reading them with the rest.
        offer != null && offer.hasProfile ->
            "$START. Loore takes them into account when it next updates your profile. $ASK"
        else -> "$START, and Loore drafts your profile from them. $ASK"
    }

    /** A Yes that brought nothing in (web `prefillRefusedText`). */
    fun refused(code: String?): String? = when (code) {
        "own_writing" -> "Your account already holds your own writing, so Loore did not fill it from the Community " +
            "Archive. To bring in your tweets, upload your X archive on the Import page."
        "nothing_found" -> "Loore did not find your tweets in the Community Archive. To bring them in, upload your X " +
            "archive on the Import page."
        else -> null
    }

    /**
     * What the wait left to say on Home, until the person has written something
     * (web `afterWaitLine`); with no starting point, why a Yes brought nothing in.
     */
    fun afterWait(user: CurrentUser?): String? {
        val point = user?.startingPoint
        if (point == null) return if (user?.prefillConsent == PrefillConsent.YES) refused(user.prefillRefused) else null
        return when {
            point.isUnderWay && point.waitedOut -> STILL_PREPARING
            point.status == "ready" && point.kind == "tweets" && point.profileLater -> PROFILE_LATER
            point.status == "failed" -> FAILED_LINE
            else -> null
        }
    }
}

/**
 * "Your public tweets are in the Community Archive" (port of the iPhone's
 * `PrefillConsentCard`, web `PrefillConsentCard`, A.202): asked only when
 * Loore knows what it has for the person's X account (the server's
 * `prefill_offer`), never when it found nothing. Two equal-weight buttons,
 * nothing preselected. `PUT /api/dashboard/user {prefill_consent}`.
 */
class PrefillConsentModel(private val app: AppState) {
    data class State(val busy: PrefillConsent? = null, val answered: PrefillConsent? = null, val error: String? = null)

    private val _state = MutableStateFlow(State())
    val state: StateFlow<State> = _state.asStateFlow()

    /** The card asks (or says what a "Not now" does) for this user. */
    fun shows(user: CurrentUser): Boolean {
        val answered = _state.value.answered
        if (answered != null) return noted(user, answered) != null
        return user.prefillOffer?.asks == true
    }

    suspend fun answer(value: PrefillConsent) {
        if (_state.value.busy != null) return
        _state.update { it.copy(busy = value, error = null) }
        try {
            app.updateUser(buildJsonObject { put("prefill_consent", value.raw) })
            _state.update { it.copy(busy = null, answered = value) }
        } catch (e: ApiError) {
            _state.update { it.copy(busy = null, error = "Couldn't save your answer. Please try again.") }
        }
    }

    companion object {
        /**
         * The card's line after "Not now" (the iPhone's `tweetSeedNoted`); null
         * after a Yes, which the card follows with "Preparing your starting
         * point…". A no on an account Loore already pre-filled does not leave
         * a blank page: what was made stays.
         */
        fun noted(user: CurrentUser, answer: PrefillConsent): String? = when {
            answer == PrefillConsent.YES -> null
            user.prefilledHandle != null ->
                "Noted. Loore brings in no more of your tweets and leaves the ones it brought in out whenever it reads through your writing. Your profile and intentions stay, and Loore keeps using them until you edit them. You can change this on your Account page."
            else -> "Noted. You can fill your account from your tweets later, on your Account page."
        }
    }
}

/**
 * "Preparing your starting point…" (port of `StartingPointModel`, #698,
 * A.202): after a Yes the server brings in, in the background, the material
 * Loore has for the person's X account: a bundle (their public tweets and the
 * profile drafted from them) or their tweets alone from the Community Archive.
 * The card follows it every 3 s; when a bundle is ready and the person is let
 * in, the app reloads who they are and opens their profile. With [endsWait]
 * (the step before Home) it reloads the user and ends at
 * anything but a wait still to be waited for, and never opens the profile.
 */
class StartingPointModel(
    private val app: AppState,
    initial: String,
    kind: String? = null,
    private val endsWait: Boolean = false,
) {
    data class State(
        val status: String,
        val kind: String? = null,
        val profileLater: Boolean = false,
        /** Why a Yes brought nothing in ("own_writing", "nothing_found"). */
        val refused: String? = null,
        /** With [endsWait]: the wait is over and the caller goes on. */
        val waitEnded: Boolean = false,
    )

    private val _state = MutableStateFlow(State(initial, kind))
    val state: StateFlow<State> = _state.asStateFlow()

    private val _status = MutableStateFlow(initial)
    val status: StateFlow<String> = _status.asStateFlow()

    /** One check; true while there is more to wait for. */
    suspend fun checkOnce(): Boolean {
        val answer = try {
            app.api.get(ApiPath.STARTING_POINT, poll = true) { it }
        } catch (e: ApiError) {
            return true // a missed check is retried on the next tick
        }
        val point = answer.obj("starting_point")?.let(StartingPoint::from)
        val next = point?.status ?: "none"
        _state.update { it.copy(kind = point?.kind ?: it.kind, profileLater = point?.profileLater ?: false) }
        if (endsWait) {
            if (point?.keepsWaiting == true) {
                setStatus(next)
                return true
            }
            app.loadUser()
            setStatus(next)
            _state.update { it.copy(waitEnded = true) }
            return false
        }
        if (next == "ready" && answer.bool("approved", false) && point?.kind != "tweets") {
            setStatus("ready")
            // Who am I: the person is let in now, so the app leaves the waitlist; then their profile
            // (a bundle's; the tweets alone have none yet).
            app.loadUser()
            app.open(AppRoute.Profile)
            return false
        }
        if (next == "none") _state.update { it.copy(refused = answer.string("prefill_refused")) }
        setStatus(next)
        return next == "checking" || next == "preparing"
    }

    private fun setStatus(value: String) {
        _status.value = value
        _state.update { it.copy(status = value) }
    }

    suspend fun run() {
        while (true) {
            delay(POLL_MS)
            if (!checkOnce()) return
        }
    }

    companion object {
        /** How often the card asks (web `STARTING_POINT_POLL_MS`). */
        const val POLL_MS = 3_000L

        fun title(status: String) = when (status) {
            "failed" -> "Your starting point isn't ready yet."
            "ready" -> "Your starting point is ready."
            else -> "Preparing your starting point…"
        }

        fun text(status: String, kind: String? = null, profileLater: Boolean = false, inFlow: Boolean = false): String {
            val tweets = kind == "tweets"
            return when (status) {
                "failed" -> "Something went wrong while bringing it in. We've been alerted and will set it up for you."
                "ready" ->
                    if (tweets) {
                        "Your public tweets are in your Loore." + (if (profileLater) " " + PrefillText.PROFILE_LATER else "")
                    } else {
                        "Your public tweets and the profile drafted from them are in your Loore."
                    }
                else -> when {
                    tweets -> "Your public tweets are on their way into your Loore. This can take a few minutes."
                    inFlow -> "Your public tweets and the profile drafted from them are on their way into your Loore. " +
                        "This can take a few minutes."
                    else -> "Your public tweets and the profile drafted from them are on their way into your Loore. " +
                        "This can take a few minutes; your profile opens here when it's ready."
                }
            }
        }
    }
}

/**
 * "Looking for your public tweets…" (port of the iPhone's `LookingForTweets`,
 * web `LookingForTweets`, A.202): while the server's check runs, a few seconds
 * at most (it stops saying "checking" after them), the screen reads who the
 * person is again until the question about them, or Home, can follow.
 */
object LookingForTweets {
    /** How often it reads the user again (web `LOOKING_POLL_MS`). */
    const val POLL_MS = 2_000L

    /** Reads the user every [POLL_MS] until the server no longer says "checking". */
    suspend fun run(app: AppState) {
        while (true) {
            delay(POLL_MS)
            app.loadUser()
            if (app.user.value?.prefillOffer?.checking != true) return
        }
    }
}

/**
 * "Your Loore is new and empty." (port of the iPhone's `EmptyAccountNotice`,
 * web `EmptyAccountNotice`, A.202; Peter, 14 December 2026: "We should just
 * inform them that their account is fresh new and invite them to import their
 * ChatGPT / Claude archives, twitter archives, etc."). Home shows it to an
 * account the server says has no entries at all (`empty_account_notice`),
 * once: the server is told when the dialog is on screen (`POST /api/dashboard/empty-notice`),
 * this phone keeps the same mark, and the person can close it. A dialog
 * since 17 December 2026 (Peter: "it should be a modal, instead"), which
 * waits while another modal of the app is on screen ([waits]).
 */
object EmptyAccountNotice {
    fun seenKey(account: Int?) = "emptyNoticeSeen.${account ?: 0}"

    /** Shown once on this phone too, so Home built again before the user is read again does not bring it back. */
    fun seenHere(account: Int?, prefs: org.loore.core.state.DevicePrefs): Boolean = prefs.bool(seenKey(account)) == true

    fun markSeen(account: Int?, prefs: org.loore.core.state.DevicePrefs) = prefs.setBool(seenKey(account), true)

    /**
     * Whether Home shows it now (decided when Home first shows; not yet
     * marked, [present] does that). While the user the app holds says the
     * account is empty, the user is read again first: it may be older than an
     * entry written since (an answer to the first question, a reply, a Voice
     * turn), and the server's "no entries" is the one that holds now (review
     * of PR 920). A read that fails keeps what the app had. Null: not decided
     * on this visit, over the Home a person without an invitation lands on
     * right after starting their free days, which asks them their first
     * question (as on the web); the next visit to Home decides.
     */
    suspend fun decide(app: AppState): Boolean? {
        if (app.takeHomeAfterStart()) return null
        val before = app.user.value ?: return false
        if (!before.emptyAccountNotice || seenHere(before.id, app.prefs)) return false
        app.loadUser()
        val user = app.user.value ?: return false
        if (user.id != before.id || !user.emptyAccountNotice || seenHere(user.id, app.prefs)) return false
        return true
    }

    /**
     * The dialog is on screen: this phone is marked and the server told, once
     * (a dialog that goes and comes back does not tell again). Not at
     * [decide]: closing the app while the Terms wait must not use it up.
     */
    suspend fun present(app: AppState) {
        val account = app.user.value?.id
        if (seenHere(account, app.prefs)) return
        markSeen(account, app.prefs)
        tellServer(app)
    }

    /**
     * Whether the dialog waits: another modal of the app is on screen. The
     * Terms (drawn over the tabs, which a dialog window would cover), the
     * Updates sheet, or a signed-in web page's sheet (pages in the browser
     * leave the app). It shows after them.
     */
    fun waits(phase: Phase, user: CurrentUser?, updates: UpdatesPayload?, web: WebPresentation?): Boolean =
        Gates.needsTerms(phase, user) || updates != null || web?.kind == WebPresentation.Kind.AUTHENTICATED

    /** Shown once: `POST /api/dashboard/empty-notice`. Not recorded (offline): shown again at the next visit, which is harmless. */
    suspend fun tellServer(app: AppState) {
        try {
            app.api.post(ApiPath.EMPTY_NOTICE) { }
        } catch (_: ApiError) {
            // Not recorded: the server says so again at the next visit.
        }
    }
}

/**
 * "Loore started your account from your public tweets…" (port of the web's
 * `PreparedAccountNotice` and the iPhone's; Peter, 15 December 2026). Home
 * shows it to an account Loore prepared ahead of its owner, whose owner got
 * no letter, once (`prepared_account_notice`), as it shows the empty-account
 * notice: the server is told when it is shown
 * (`POST /api/dashboard/prepared-notice`), this phone keeps the same mark,
 * and "Got it" closes it.
 */
object PreparedAccountNotice {
    fun seenKey(account: Int?) = "preparedNoticeSeen.${account ?: 0}"

    fun seenHere(account: Int?, prefs: org.loore.core.state.DevicePrefs): Boolean = prefs.bool(seenKey(account)) == true

    fun markSeen(account: Int?, prefs: org.loore.core.state.DevicePrefs) = prefs.setBool(seenKey(account), true)

    /** What Home shows now (decided when Home first shows), or null; when it shows, it is marked seen here. */
    fun decide(app: AppState): PreparedNotice? {
        val user = app.user.value ?: return null
        val notice = user.preparedAccountNotice ?: return null
        if (seenHere(user.id, app.prefs)) return null
        markSeen(user.id, app.prefs)
        return notice
    }

    /** Shown once: `POST /api/dashboard/prepared-notice`. Not recorded (offline): this phone's mark holds. */
    suspend fun tellServer(app: AppState) {
        try {
            app.api.post(ApiPath.PREPARED_NOTICE) { }
        } catch (_: ApiError) {
            // Not recorded: this phone's mark holds.
        }
    }
}

/** The Welcome page's words that depend on the server (web `WelcomePage`, the iPhone's `WelcomeView`). */
object WelcomeText {
    const val WELCOME_QUESTION = "What brought you to Loore — and what are you hoping to find here?"

    /**
     * The first-entry card's question (PR 883): for a person who signed up
     * without an invitation, the first sentence of the question Loore asks
     * them first once their free period runs, the server's words; else the
     * welcome question.
     */
    fun firstEntryPrompt(freePeriod: org.loore.core.model.FreePeriodState?): String =
        freePeriod?.questionHeading ?: WELCOME_QUESTION

    /**
     * The greeting's sentence (web `welcomeIntro`): with the Beta's wording
     * (the user's `beta_wording`) it says Beta instead of alpha.
     */
    fun intro(betaWording: Boolean): String =
        if (betaWording) {
            "You're one of the first people here. Loore is in Beta — still changing. Your experience and your feedback shape what Loore becomes."
        } else {
            "You're one of the first people here. This is an alpha — things are raw, evolving, alive. Your experience and your feedback shape what Loore becomes."
        }
}
