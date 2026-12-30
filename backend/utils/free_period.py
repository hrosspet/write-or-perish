"""The free period that starts per person, in a dialog (#849).

Peter, 2026-12-10 (docs/experiments/FIRST-LETTERS.md, "The free period"):

* D1. The free period is 14 days per person and starts when the person
  chooses to start it in a dialog, which appears the first time they open
  anything other than their letter or their first reflection.
* D2. Until they start, nothing else can be done: only the letter and the
  first reflection are open, plus what an account without a subscription
  can always do (sign out, the terms, its data download, deleting it).
  Enforced here, on the server (refuse_before_start).
* D3. "Not now" returns them to the first reflection, which can be
  continued; the dialog comes again at the next step outside.
* D4. The first reflection before the start has a limit (reflection_usage);
  at the limit Loore's reply closes the reflection and the thread stays
  readable.
* D5. No card before or during the period. At its end the person is told
  and offered the subscription; nothing converts by itself.
* D6. The same rule for people without a letter (Peter, 2026-12-11:
  "The same rule for everyone"): the period lives on the account
  (User.free_period_*), and a source only offers it and says whether its
  offer still holds. See SOURCES; the uninvited period's own parts are
  utils/signup_reflection.py.
* D8. No card before the free period (Peter, 2026-12-14: "we decided
  against card before the free period"): no checkout carries trial days
  (utils/stripe_billing), and an approved account without a letter, with
  no free run used, is offered the period whatever the switch below says
  (offer_to_uninvited). UNINVITED_FREE_PERIOD decides only how such a
  person gets in: on, they are let in at sign-up ("with the switch on
  they should get the free period without the card"), up to the daily
  number of the waiting list (utils/trial_alerts); off, they wait for the
  admin from the first sign-up ("with the switch off uninvited people
  should go to the waiting list"; waits_without_letter), a prepared
  account without a letter too (hold_prepared_at_sign_in).
* D7. Invitations accepted before #849 keep their cohort's Free until
  (utils/cohort.free_access reads it for an account with no source).

Where it applies: COHORT_V1 on and the Beta's rules applying
(utils/subscriptions.beta_rules_apply: FREE_PERIODS_ENABLED or
PAYMENTS_ENABLED), an account offered a period by a source whose offer
still holds (a live invitation it accepted), and with no access of its own
(own_access: an admin, a plan set by hand, an alpha tester's month, a
subscription that gives access). With the rules off nothing here changes
what an account can do, as for every rule of the subscriptions (an
invited account is on the "alpha" plan then, utils/subscriptions).

Before the payment provider is live (Peter, 2026-12-14: "The free period
dialog and the 14 day counter must work for Beta independent of Stripe";
FREE_PERIODS_ENABLED with PAYMENTS_ENABLED off) everything above works as
with payments on, and:

* a period that ends while no payment can be taken keeps the account open
  (kept_open), under the period's ceiling; the clients say so;
* the day payments go on, every period started while no payment could be
  taken runs at least SWITCH_GRACE_DAYS after the switch
  (settle_when_payments_open), then ends as any other.

The states: "not_started" (offered, not started: held at the letter and
the first reflection), "running" (let in with the paid set, as a plan set
by hand, through utils/cohort.free_access; the trial's ceiling counts from
the start), "ended" (the subscription gate's state "none": SubscribePage,
NoSubscriptionView; while no payment can be taken, kept open instead:
kept_open).
"""
import difflib
import logging
import re
from datetime import datetime, timedelta

from flask import current_app, has_app_context, jsonify

from backend.extensions import db
from backend.models import Node, User
from backend.utils.timefmt import iso_utc

logger = logging.getLogger(__name__)

# ── The sources ─────────────────────────────────────────────────────────
# A source offers an account its period (User.free_period_source) and says
# whether the offer still holds: "cohort", an invitation of the first
# letters accepted; "signup", an account without a letter (offered at its
# first request once let in or approved, offer_to_uninvited; no first
# reflection before the start: its question comes once the period runs,
# utils/signup_reflection).
SOURCE_COHORT = "cohort"
SOURCE_SIGNUP = "signup"
SOURCES = (SOURCE_COHORT, SOURCE_SIGNUP)

# ── Codes and sentences ─────────────────────────────────────────────────
NOT_STARTED_CODE = "free_period_not_started"
NOT_STARTED_MESSAGE = ("Start your free period to open the rest of Loore. "
                       "Your letter and your first reflection stay open.")
# An uninvited person has no letter and no first reflection before the
# start (the dialog's words for them: "Loore opens when you start your
# free period").
NOT_STARTED_MESSAGE_UNINVITED = "Start your free period to open Loore."
# A write in the first reflection after its limit: the same code (the
# clients open the dialog), with this reason.
LIMIT_REASON = "first_reflection_limit"
LIMIT_MESSAGE = ("Your first reflection has reached its length before the "
                 "free period. Start your free period to go on.")

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# INTRODUCED HEURISTIC: the in-app line that the period ends, shown from
# this many days before its end (web).
ENDING_NOTICE_DAYS = 3
# INTRODUCED HEURISTIC: the day payments go on, a period started while no
# payment could be taken runs at least this many days after the switch,
# with the ordinary "ends soon" notice: a person whose days ended (or
# would end within them) is told before the subscribe page comes.
SWITCH_GRACE_DAYS = 3
# INTRODUCED HEURISTIC: the first message said the prepared question when
# its words, lower-cased and without punctuation, hold the question's, or
# are this close to them as a whole (difflib's ratio): the prompt asks for
# the question word for word and nothing else.
QUESTION_MATCH_RATIO = 0.85
# The fewest characters a question needs to be looked for (shorter ones
# would match by accident).
QUESTION_MIN_CHARS = 12
# Nodes of the first reflection read for its usage (a thread of an
# evening has a few dozen; the limit stops it far below this).
MAX_REFLECTION_NODES = 500
# The longest a free period may be, in days (the founder's form).
MAX_DAYS = 365
# INTRODUCED HEURISTIC: Loore's replies in the first reflection that may
# fail before the start after their call was billed (a cost row with a
# cost), per account; after this many, no reply is asked for again until
# the period starts. A failure that cost nothing (an outage, a refusal
# for an account reason, a 429) never counts.
MAX_FAILED_REPLIES = 3
# INTRODUCED HEURISTICS: the length cap of a first reflection before the
# start (Peter, 2026-12-11: "the length cap needs to be there for both
# invited and not invited people"; since the same day an uninvited person
# has no first reflection before the start, so it applies to invited
# people's; config
# FIRST_REFLECTION_CONVERSATION_TOKENS, FIRST_REFLECTION_REPLY_TOKENS,
# FIRST_REFLECTION_THINKING_TOKENS):
# - the conversation: the person's writing and Loore's replies in the
#   thread, by their stored sizes (Node.token_count). The prompt, the
#   prepared profile and intentions and the letter are not counted: they
#   are Loore's, differ by account, and must never take the person's room.
#   A write that would take the conversation over it is refused with the
#   limit's reason, as a turn after the limit is. Two writes of the
#   largest size one write may have (100,000 characters, about 25,000
#   tokens) and their replies stay under it.
# - a reply's visible text: at most this many tokens, ended at a sentence.
# - the model's room to think before it: thinking and visible text share
#   one output ceiling (Opus 5.5 always thinks; OpenAI counts reasoning in
#   it), and no thinking budget is configured; this keeps the room every
#   reply has today (32,000 in all), so no reply thinks less than before.
REFLECTION_CONVERSATION_TOKENS = 60_000
REFLECTION_REPLY_TOKENS = 4_000
REFLECTION_THINKING_TOKENS = 28_000


def _config():
    return current_app.config if has_app_context() else {}


def turn_limit():
    """Peter, 2026-12-10 (five): the person's turns in the first reflection before the
    start, counted from the reply that said the prepared question."""
    return int(_config().get("FIRST_REFLECTION_TURNS") or 5)


def audio_limit_seconds():
    """Peter, 2026-12-10 (two hours): the minutes of the person's recordings
    in the first reflection before the start, in all."""
    return 60 * int(_config().get("FIRST_REFLECTION_AUDIO_MINUTES") or 120)


def default_days():
    return int(_config().get("SUBSCRIPTION_TRIAL_DAYS") or 14)


def shows_price():
    """Whether the web dialog (and the first reflection's prompt) names
    Standard's price. Off by default (Peter, 2026-12-13: only the pricing
    page names prices)."""
    return bool(_config().get("FREE_PERIOD_DIALOG_SHOWS_PRICE", False))


def open_sign_up(config=None):
    """Whether a person without a letter is let in at sign-up (D8):
    UNINVITED_FREE_PERIOD and COHORT_V1 on (signup_enabled), and the
    Beta's rules applying (FREE_PERIODS_ENABLED or PAYMENTS_ENABLED).
    Then the free days start when they sign up, with
    no card (the dialog right after the terms), and the waiting list holds
    only from the day's number (utils/trial_alerts). False with the switch
    off (payments and COHORT_V1 on): they join the waiting list, and get
    the same free days once the admin lets them in. The public pricing
    page reads it
    (subscriptions.public_prices, ``open_sign_up``)."""
    cfg = config if config is not None else _config()
    if not signup_enabled(cfg):
        return False
    from backend.utils.subscriptions import beta_rules_apply
    return bool(beta_rules_apply(cfg))


def _now():
    return datetime.utcnow()


# ── Who it applies to ───────────────────────────────────────────────────

def own_access(user):
    """Access of the account's own, apart from a free period: an admin, a
    plan set by hand (alpha, pro), an alpha tester's free month (to come
    or running), a subscription that gives access. Such an account is
    never held at its letter and is shown no dialog."""
    return bool(getattr(user, "is_admin", False)
                or (getattr(user, "plan", None) or "free")
                in User.VOICE_MODE_PLANS
                or getattr(user, "alpha_free_month_upcoming", False)
                or getattr(user, "alpha_free_month_active", False)
                or getattr(user, "subscription_grants_access", False))


def signup_enabled(config=None):
    """The switch for people without a letter is on: UNINVITED_FREE_PERIOD
    and COHORT_V1 (the Beta's rules are asked where it applies). Off by
    default. On, such a person is let in at sign-up (up to the waiting
    list's daily number); off, they wait for the admin (D8)."""
    cfg = config if config is not None else _config()
    return bool(cfg.get("UNINVITED_FREE_PERIOD")) and bool(
        cfg.get("COHORT_V1"))


def periods_without_letter(config=None):
    """An approved account without a letter is offered the free period
    (D8): COHORT_V1 on and the Beta's rules applying (FREE_PERIODS_ENABLED
    or PAYMENTS_ENABLED), whatever UNINVITED_FREE_PERIOD says. No
    query."""
    cfg = config if config is not None else _config()
    if not cfg.get("COHORT_V1"):
        return False
    from backend.utils.subscriptions import beta_rules_apply
    return bool(beta_rules_apply(cfg))


def waits_without_letter(user, config=None):
    """With the Beta's rules and COHORT_V1 on and UNINVITED_FREE_PERIOD
    off (Peter,
    2026-12-14: "with the switch off uninvited people should go to the
    waiting list"): *user* has no letter (none bound to it, none open for
    its X account: has_letter), so an account that was never approved
    waits for the admin from its first request, a prepared one too
    (utils/trial_alerts.held_at_gate). False with the switch on (the
    daily number decides then), with the rules or COHORT_V1 off, and for
    an account with a letter. At most two indexed queries, and none
    unless the switch is off with the rules and COHORT_V1 on."""
    if user is None or not periods_without_letter(config):
        return False
    if signup_enabled(config):
        return False
    return not has_letter(user)


class ReflectionCaps:
    """The length cap of a first reflection before the start: the
    conversation's tokens, a reply's visible tokens, and the reply call's
    output ceiling (the room to think plus the visible reply)."""

    def __init__(self, conversation, reply, thinking):
        self.conversation = conversation
        self.reply = reply
        self.thinking = thinking

    @property
    def output(self):
        return self.thinking + self.reply


def caps_config(config=None):
    """ReflectionCaps from the settings (unset, 0 or unreadable: the
    defaults above)."""
    cfg = config if config is not None else _config()

    def number(name, default):
        try:
            value = int(cfg.get(name) or 0)
        except (TypeError, ValueError):
            value = 0
        return value if value > 0 else default
    return ReflectionCaps(
        number("FIRST_REFLECTION_CONVERSATION_TOKENS",
               REFLECTION_CONVERSATION_TOKENS),
        number("FIRST_REFLECTION_REPLY_TOKENS", REFLECTION_REPLY_TOKENS),
        number("FIRST_REFLECTION_THINKING_TOKENS",
               REFLECTION_THINKING_TOKENS))


# A sentence's end: . ! ? or … with any closing quotes or brackets, then
# a space, a line break or the text's end.
_SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*(?=\s|$)")


def end_reply_cleanly(text, reply_tokens, truncated=False):
    """A first-reflection reply as it is kept: at most *reply_tokens*
    (4 characters a token, as Node.token_count counts), ended at its last
    complete sentence when it was longer or was cut by the output ceiling
    (*truncated*), never mid-sentence. A text with no sentence end in it
    is cut at a word, with an ellipsis. Shorter, complete replies are
    returned as they are."""
    if not text:
        return text
    limit = max(1, int(reply_tokens)) * 4
    if len(text) <= limit and not truncated:
        return text
    head = text[:limit]
    ends = list(_SENTENCE_END.finditer(head))
    if ends:
        return head[:ends[-1].end()].rstrip()
    cut = head.rstrip()
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space].rstrip()
    return cut + "…"


def terms_accepted(user):
    """The account accepted the current terms (the who-am-I's
    terms_up_to_date)."""
    from backend.routes.dashboard import _terms_up_to_date
    return bool(user is not None and _terms_up_to_date(user))


TERMS_CODE = "terms_not_accepted"
TERMS_MESSAGE = "Accept Loore's terms first."


def offer_holds(user):
    """The source that offered *user*'s period still offers it: for a
    cohort, COHORT_V1 is on and a live invitation is bound to the account
    (the founder's Close or a "Not for me" ends it); for an account
    without a letter, COHORT_V1 is on, started or not (D8: the period is
    offered whatever UNINVITED_FREE_PERIOD says, so turning that switch
    off withdraws no offer and ends no period). False for no source."""
    source = getattr(user, "free_period_source", None)
    if source == SOURCE_COHORT:
        from backend.utils import cohort as ch
        return ch.cohort_enabled() and ch.has_live_invitation(user.id)
    if source == SOURCE_SIGNUP:
        from backend.utils.cohort import cohort_enabled
        return cohort_enabled()
    return False


def state(user, now=None):
    """"not_started", "running", "ended", or None (no period offered, or
    its offer no longer holds). Whatever the account's own access: the
    callers that show or hold anything ask applies() first."""
    if user is None or getattr(user, "id", None) is None:
        return None
    if not getattr(user, "free_period_source", None) \
            or not getattr(user, "free_period_days", None):
        return None
    if not offer_holds(user):
        return None
    if user.free_period_started_at is None:
        return "not_started"
    if user.free_period_ends_at and (now or _now()) < user.free_period_ends_at:
        return "running"
    return "ended"


def free_run_used(user):
    """The account had its free run another way: a subscription's trial
    (used, or one that ran), an alpha tester's free month, or a paid
    subscription. One free run per account (#849): such an account is not
    offered a period that has not started, and its Checkout gives no
    trial after a period it started (utils/stripe_billing)."""
    return bool(getattr(user, "subscription_trial_used", False)
                or getattr(user, "subscription_trial_start", None) is not None
                or getattr(user, "is_alpha_tester", False)
                or getattr(user, "subscription_ever_paid", False))


def applies(user):
    """The period is what lets *user* in, so the clients show it and the
    server holds the account before its start: the Beta's rules applying
    (FREE_PERIODS_ENABLED or PAYMENTS_ENABLED), a period offered whose
    offer holds, no access of the account's own, and, for a period not
    started, no free run used another way (free_run_used)."""
    from backend.utils.subscriptions import beta_rules_apply
    if user is None or not beta_rules_apply():
        return False
    st = state(user)
    if st is None or own_access(user):
        return False
    return not (st == "not_started" and free_run_used(user))


def used_elsewhere(user):
    """A period not started, which free_run_used keeps from starting (the
    start route says so with its own code)."""
    from backend.utils.subscriptions import beta_rules_apply
    return bool(user is not None and beta_rules_apply()
                and state(user) == "not_started" and not own_access(user)
                and free_run_used(user))


def before_start(user):
    """Held at the letter and the first reflection (D2)."""
    return applies(user) and state(user) == "not_started"


# ── Before the payment provider is live ─────────────────────────────────

def payments_open(config=None):
    """A payment can be taken now (utils/subscriptions.payments_enabled)."""
    from backend.utils.subscriptions import payments_enabled
    return payments_enabled(config)


def lets_in(user, now=None):
    """The period lets *user* in (utils/cohort.free_access): it runs, or
    it ended while no payment can be taken (kept_open)."""
    st = state(user, now)
    return st == "running" or (st == "ended" and not payments_open())


def kept_open(user, now=None):
    """The period ended while no payment can be taken: the account stays
    open, as while the period ran, until payments go on (Peter has not
    objected to this default; the alternative is that such a person
    lapses and waits). The period's ceiling keeps counting from its
    start. False while payments are on: an ended period then is the
    subscribe page."""
    return bool(user is not None and not payments_open()
                and state(user, now) == "ended")


def _settle_memo():
    """Per app (so per process and per test app): whether this process
    has settled the periods since payments went on."""
    if not has_app_context():
        return None
    return current_app.extensions.setdefault("loore_free_period_switch", {})


def settle_when_payments_open(now=None):
    """The day payments go on (Peter, 2026-12-14, the careful behaviour):
    every period started while no payment could be taken
    (``free_period_started_unpaid``) runs until at least SWITCH_GRACE_DAYS
    after now, and its mark is cleared, in one UPDATE. A period that ended
    during the time without payments gets those days with the ordinary
    "ends soon" notice, then the ordinary end with Subscribe; one that
    would end within them runs to their end; one that runs longer keeps
    its own end. Nothing else changes: no charge, no card trial, no second
    period (the source, the days and the start stay; free_run_used is
    untouched).

    The alpha testers' month follows the same rule (A.225): a month given
    while no payment could be taken (``alpha_free_unpaid``) that ended, or
    ends within SWITCH_GRACE_DAYS, runs until then; one that runs longer,
    or has not started, keeps its dates; the mark is cleared.

    Asked by the request gate before anything reads a period
    (subscriptions.refuse_not_let_in), once per process while payments
    are on: the switch is a restart with PAYMENTS_ENABLED and a live key,
    and after it no period is started unpaid. Seen again while no payment
    can be taken, the memo is cleared, so a later switch settles again.
    A failure is logged and asked again at the next request. Returns how
    many periods and alpha months were moved."""
    memo = _settle_memo()
    if memo is None:
        return 0
    if not payments_open():
        memo.pop("done", None)
        return 0
    if memo.get("done"):
        return 0
    from sqlalchemy import case
    now = now or _now()
    until = now + timedelta(days=SWITCH_GRACE_DAYS)
    try:
        periods = db.session.query(User.id).filter(
            User.free_period_started_unpaid.is_(True)).first() is not None
        months = db.session.query(User.id).filter(
            User.alpha_free_unpaid.is_(True)).first() is not None
        if not periods and not months:
            memo["done"] = True
            return 0
        moved = months_moved = 0
        if periods:
            moved = User.query.filter(
                User.free_period_started_unpaid.is_(True)).update(
                {User.free_period_ends_at: case(
                    (User.free_period_ends_at.is_(None), until),
                    (User.free_period_ends_at < until, until),
                    else_=User.free_period_ends_at),
                 User.free_period_started_unpaid: None},
                synchronize_session=False)
        if months:
            months_moved = _settle_alpha_months(until)
        db.session.commit()
    except Exception:  # noqa: BLE001 - the gate must answer; asked again
        logger.exception("Settling the free periods after payments went "
                         "on failed")
        db.session.rollback()
        return 0
    memo["done"] = True
    from backend.utils.cohort import forget_cohort_cache
    forget_cohort_cache()
    if moved:
        logger.info("Payments are on: %s free periods started while no "
                    "payment could be taken run until at least %s", moved,
                    until.isoformat())
    if months_moved:
        logger.info("Payments are on: %s alpha testers' months given while "
                    "no payment could be taken run until at least %s",
                    months_moved, until.isoformat())
    return moved + months_moved


def _settle_alpha_months(until):
    """settle_when_payments_open for the alpha testers' month: every month
    marked ``alpha_free_unpaid`` that ends before *until* ends then; every
    mark is cleared. Does not commit. Returns how many months moved."""
    moved = User.query.filter(
        User.alpha_free_unpaid.is_(True),
        User.alpha_free_granted_at.isnot(None),
        User.alpha_free_start.isnot(None),
        User.alpha_free_until.isnot(None),
        User.alpha_free_until < until).update(
        {User.alpha_free_until: until, User.alpha_free_unpaid: None},
        synchronize_session=False)
    User.query.filter(User.alpha_free_unpaid.is_(True)).update(
        {User.alpha_free_unpaid: None}, synchronize_session=False)
    return moved


# ── Offering and starting ───────────────────────────────────────────────

def offer(user, source, days):
    """Offer *user* a period of *days* from *source*, unless one was
    offered already: one period per account (a second invitation gives no
    second period). Does not commit. Returns True when offered now."""
    if getattr(user, "free_period_source", None):
        return False
    user.free_period_source = source
    user.free_period_days = max(1, min(int(days), MAX_DAYS))
    return True


def start(user, now=None):
    """The dialog's Start: the period runs from now for its days. Once
    (a second press changes nothing). The trial's ceiling starts counting
    now (utils/spend.trial_ceiling_start), so a block an earlier ceiling
    left is reconciled at once. Never for an account whose free run was
    used another way (free_run_used). Commits. Returns True when started
    now."""
    if free_run_used(user):
        return False
    now = now or _now()
    started = User.query.filter(
        User.id == user.id,
        User.free_period_started_at.is_(None),
        User.free_period_days.isnot(None)).update(
        {User.free_period_started_at: now,
         User.free_period_ends_at: now + timedelta(
             days=int(user.free_period_days or 0)),
         # Before the payment provider is live: the switch's days come to
         # it (settle_when_payments_open).
         User.free_period_started_unpaid: (
             None if payments_open() else True)},
        synchronize_session=False)
    db.session.commit()
    db.session.refresh(user)
    from backend.utils.cohort import forget_cohort_cache
    forget_cohort_cache()
    if started:
        from backend.utils.spend import reconcile_trial_cap
        reconcile_trial_cap(user, _config())
        db.session.commit()
    return bool(started)


def offer_to_uninvited(user):
    """The offer to an account without a letter (Peter, 2026-12-11: "The
    same rule for everyone"; 2026-12-14: no card before the free period),
    asked by the request gate for every request of an approved account
    while payments are on (subscriptions.refuse_not_let_in), before
    anything else of the gate: an account let in or approved by the admin
    (the waiting list holds one before that: utils/trial_alerts, and
    waits_without_letter while UNINVITED_FREE_PERIOD is off), not blocked
    or held as spam, not being deleted, with no access of its own
    (own_access: an admin, a plan set by hand, an alpha tester's month, a
    subscription), no free run used (free_run_used: a subscription's
    trial, an alpha tester's month, a payment), no period offered before,
    with the current terms accepted, and with no letter (has_letter: an
    invitation of the first letters bound to it in any state, or open for
    its X account, whose own rule applies, the founder's Close included)
    is offered SUBSCRIPTION_TRIAL_DAYS: the dialog that starts the period
    comes, never the subscribe page ("approved" + "no letter" + "never had
    a free period" + "no subscription": D8). An account prepared in
    advance is offered it too (Peter, 2026-12-14), and so is one let in
    before this rule. The first question comes once the period runs
    (utils/signup_reflection).
    One conditional update (two requests at once offer it once). Nothing,
    and no query, while COHORT_V1 or the Beta's rules are off. Commits.
    Returns True when offered now."""
    if user is None or getattr(user, "free_period_source", None):
        return False
    if not periods_without_letter():
        return False
    if getattr(user, "deleted_at", None) is not None:
        return False
    if own_access(user) or free_run_used(user):
        return False
    # An alpha account moved to the Beta's waiting list waits for an
    # invitation (A.225; utils/alpha_waiting_list).
    if getattr(user, "alpha_waitlisted_at", None) is not None:
        return False
    from backend.utils.approval import counts_as_approved
    if not counts_as_approved(user):
        return False
    if not terms_accepted(user):
        return False
    if has_letter(user):
        return False
    user = getattr(user, "_get_current_object", lambda: user)()
    offered = User.query.filter(
        User.id == user.id,
        User.free_period_source.is_(None)).update(
        {User.free_period_source: SOURCE_SIGNUP,
         User.free_period_days: max(1, min(default_days(), MAX_DAYS))},
        synchronize_session=False)
    db.session.commit()
    db.session.refresh(user)
    from backend.utils.cohort import forget_cohort_cache
    forget_cohort_cache()
    return bool(offered)


def hold_prepared_at_sign_in(user, now=None):
    """The first sign-in to an account prepared in advance (a Community
    Archive or X pre-fill, a bundle load: trial_alerts.prepared_ahead)
    that nobody has signed in to (prepared_accounts.is_prepared), with no
    letter, while UNINVITED_FREE_PERIOD is off with the Beta's rules and
    COHORT_V1 on (waits_without_letter): such an account was usually
    approved ahead of its owner, by the pre-fill, so the request gate
    would not hold it.
    It joins the waiting list now, as a new account does ("a prepared
    account without a letter is held too", Peter, 2026-12-14): not
    approved, held (``approval_hold_at``) until the admin's Activate,
    which then offers it the free period (offer_to_uninvited). Not an
    admin, not one with access of its own or a free run used (an alpha
    tester, a plan set by hand such as "pro", a subscription), not one
    blocked, held as spam or being deleted. Not one the admin activated by
    hand (``approved_by_hand_at``: Activate, Activate & Welcome, whose
    email says the account is approved), switch on or off, and not one
    with a free period of its own (offered by a letter, or carried over
    from the person's email account: prepared_accounts.open_prepared).
    Every sign-in finisher asks it before the sign-in is recorded
    (prepared_accounts.leave_alpha_at_sign_in, after an "alpha" plan
    nobody used became "free"). Commits when it held the account. Returns
    True then."""
    if user is None or getattr(user, "is_admin", False):
        return False
    # Its state now first: an account not let in at this moment (blocked,
    # deactivated, held as spam, being deleted) stays as it is, whatever
    # its records say.
    from backend.utils.approval import approved_now
    if not approved_now(user):
        return False
    if getattr(user, "approved_by_hand_at", None) is not None:
        return False
    if getattr(user, "free_period_source", None):
        return False
    from backend.utils.trial_alerts import prepared_ahead
    if not prepared_ahead(user):
        return False
    from backend.utils.prepared_accounts import is_prepared
    if not is_prepared(user):
        return False
    if own_access(user) or free_run_used(user):
        return False
    if not waits_without_letter(user):
        return False
    now = now or _now()
    user.approved = False
    user.approval_hold_at = now
    user.let_in_at = None
    db.session.commit()
    logger.info("Prepared account %s without a letter waits for approval "
                "(UNINVITED_FREE_PERIOD off)", user.id)
    return True


def has_letter(user):
    """*user* has a letter: an invitation of the first letters bound to
    it (any state), or one nobody accepted yet open for its X account
    (_bound_or_invited). Ids and handles only."""
    return _bound_or_invited(user)


def _bound_or_invited(user):
    """An invitation of the first letters is bound to *user* (any state),
    or one that nobody accepted yet is open for its X account (its X id,
    else its handle as seen at the last X sign-in;
    cohort.invitation_is_for). Ids and handles only."""
    from sqlalchemy import and_, or_
    from backend.models import CohortInvitation
    if db.session.query(CohortInvitation.id).filter(
            CohortInvitation.user_id == user.id).first() is not None:
        return True
    whose = []
    if getattr(user, "twitter_id", None):
        whose.append(CohortInvitation.x_id == str(user.twitter_id))
    handle = (getattr(user, "twitter_handle", None) or "").strip().lower()
    if handle:
        whose.append(and_(CohortInvitation.x_id.is_(None),
                          CohortInvitation.x_handle == handle))
    if not whose:
        return False
    return db.session.query(CohortInvitation.id).filter(
        or_(*whose),
        CohortInvitation.user_id.is_(None),
        CohortInvitation.claimed_at.is_(None),
        CohortInvitation.declined_at.is_(None),
        CohortInvitation.closed_at.is_(None)).first() is not None


def take_over_for_invitation(user, days):
    """An account offered the uninvited sign-up's period accepts an
    invitation before starting it: the letter's period takes its place
    (source "cohort", the cohort's days), so the letter and its first
    reflection come before the start. A period started stays as it is
    (one per account). Does not commit. Returns True when it moved."""
    if (getattr(user, "free_period_source", None) != SOURCE_SIGNUP
            or getattr(user, "free_period_started_at", None) is not None):
        return False
    user.free_period_source = SOURCE_COHORT
    user.free_period_days = max(1, min(int(days), MAX_DAYS))
    return True


def set_days_before_start(user_ids, days):
    """The founder changed a cohort's length: the accounts of its live
    invitations that have not started theirs get it. Does not commit."""
    if not user_ids:
        return 0
    return User.query.filter(
        User.id.in_(list(user_ids)),
        User.free_period_source == SOURCE_COHORT,
        User.free_period_started_at.is_(None)).update(
        {User.free_period_days: days}, synchronize_session=False)


# ── What the clients get ────────────────────────────────────────────────

def price():
    """Standard's monthly price, as the subscribe page shows it, for the
    dialog (O1); None when the dialog says no price."""
    if not shows_price():
        return None
    from backend.utils.subscriptions import level_price_cents
    cents = level_price_cents("standard")
    if not cents:
        return None
    return {"cents": cents,
            "currency": (_config().get("SUBSCRIPTION_CURRENCY")
                         or "usd").lower()}


def price_words(p=None):
    """"$30" (or "30 EUR") for a price(); None without one."""
    p = p if p is not None else price()
    if not p:
        return None
    amount = p["cents"] / 100.0
    shown = f"{amount:.0f}" if amount == int(amount) else f"{amount:.2f}"
    if p["currency"] == "usd":
        return f"${shown}"
    return f"{shown} {p['currency'].upper()}"


def price_sentence():
    """What the first reflection's prompt says the period leads to (the
    dialog's own words, O1): the price when the dialog names it."""
    words = price_words()
    if words:
        return ("Before the days end, Loore tells them; when they end, "
                f"it offers a subscription, {words} a month plus tax "
                "where it applies.")
    return ("Loore is a paid product: before the days end, it tells them; "
            "when they end, it offers a subscription.")


# The first reflection's prompt's line on cost while the Beta's rules are
# off: the words it had before #849, unchanged (no period starts and no
# price is named on such a server: Beta wording goes live with the Beta).
COST_LINE_WITHOUT_PAYMENTS = (
    "Loore is in its Beta and it is free for an initial period for the "
    "user now. The pricing is shown to the user in Loore before the free "
    "period ends, and the user is told in Loore before anything is "
    "charged.")


def cost_line(days):
    """The first reflection's prompt's line on cost (#849), filled when its
    thread is made: with the Beta's rules on (payments on, or not yet
    possible), the period the person starts themselves, its *days* and the
    price the dialog names; off, the line as it was."""
    from backend.utils.subscriptions import beta_rules_apply
    if not beta_rules_apply():
        return COST_LINE_WITHOUT_PAYMENTS
    return ("Loore is in its Beta. This first conversation is free. The "
            "rest of Loore opens when the user starts their free period, "
            "which they do themselves in Loore whenever they choose: "
            f"{int(days)} days of everything, with no card. "
            f"{price_sentence()} Nothing is charged unless they choose a "
            "subscription then.")


def payload(user, now=None):
    """The current user's ``free_period``: None, or {state, days,
    started_at, ends_at, ending_soon, kept_open, price}. ``ending_soon``:
    running and ENDING_NOTICE_DAYS or fewer days left (the web's notice).
    ``kept_open``: ended while no payment can be taken, so the account
    stays open (kept_open; the clients say that subscriptions are not open
    yet)."""
    if not applies(user):
        return None
    now = now or _now()
    st = state(user, now)
    ends = user.free_period_ends_at
    out = {
        "state": st,
        "days": int(user.free_period_days),
        "started_at": iso_utc(user.free_period_started_at),
        "ends_at": iso_utc(ends),
        "ending_soon": bool(
            st == "running" and ends is not None
            and now >= ends - timedelta(days=ENDING_NOTICE_DAYS)),
        "kept_open": bool(st == "ended" and not payments_open()),
        "price": price(),
        # "cohort" or "signup": the clients' words differ where an invited
        # person has a letter and an uninvited one has none.
        "source": user.free_period_source,
    }
    if user.free_period_source == SOURCE_SIGNUP:
        # The question shown once the period runs (its audio, when the
        # file is there, and ``pending`` while it is still to be shown),
        # the one place the clients read it.
        from backend.utils.signup_reflection import question_json
        out["question"] = question_json(user)
    if st == "not_started":
        # Where the web's "Not now" and navigation bar lead: the letter,
        # and the first reflection once it was opened; for an uninvited
        # person, none of them: the dialog, and Account.
        out["paths"] = _paths(user)
    return out


def _paths(user):
    source = getattr(user, "free_period_source", None)
    if source == SOURCE_COHORT:
        from backend.utils.cohort import reflection_paths
        return reflection_paths(user)
    if source == SOURCE_SIGNUP:
        # Nothing before the start: no letter, no first reflection.
        return {"letter": None, "start": None, "reflection": None}
    return None


def user_fields(user):
    """The who-am-I's ``free_period`` key: present while COHORT_V1 is on
    (the only source so far), absent otherwise, as ``cohort`` is."""
    from backend.utils.cohort import cohort_enabled
    if not cohort_enabled() or user is None:
        return {}
    return {"free_period": payload(user)}


# ── The first reflection and its limit (D4, O2) ─────────────────────────

class FirstReflection:
    """A first reflection with a limit before the start: its thread's
    root, the question prepared for it, and the record that keeps what
    was found (for a cohort, the invitation: its
    reflection_question_node_id and reflection_limit_at)."""

    def __init__(self, root_id, question, record, open_paths=None):
        self.root_id = root_id
        self._question = question
        self.record = record
        self.open_paths = open_paths
        # Something was kept on the record in this request (to commit).
        self.wrote = False

    @property
    def question(self):
        return self._question() if callable(self._question) else \
            self._question


def first_reflection(user):
    """*user*'s first reflection (the source's), or None: for a cohort,
    the live invitation's reflection thread, once the person opened it."""
    source = getattr(user, "free_period_source", None)
    if source == SOURCE_COHORT or source is None:
        from backend.utils import cohort as ch
        return ch.first_reflection_of(user)
    # The uninvited sign-up has none before the start (Peter, 2026-12-11:
    # the decision to start comes right after sign-up); its question comes
    # once the period runs (utils/signup_reflection).
    return None


def in_thread(refl, node_id):
    """*node_id* is in the first reflection's thread (its root included)."""
    if refl is None or node_id is None:
        return False
    try:
        node_id = int(node_id)
    except (TypeError, ValueError):
        return False
    if node_id <= 0:
        return False
    from backend.utils.thread_tree import thread_root_of
    return thread_root_of([node_id]).get(node_id) == refl.root_id


def _norm(text):
    return " ".join(re.sub(r"[^\w]+", " ", (text or "").lower()).split())


def says_question(reply_text, question):
    """Whether a reply of Loore's said *question* (QUESTION_MATCH_RATIO)."""
    q, r = _norm(question), _norm(reply_text)
    if len(q) < QUESTION_MIN_CHARS or not r:
        return False
    if q in r:
        return True
    return difflib.SequenceMatcher(None, q, r).ratio() >= QUESTION_MATCH_RATIO


class Usage:
    """How much of the first reflection's limit is used: the person's
    turns counted (from the reply that said the question; without one,
    every write after their first, which answers "are you ready?"), the
    seconds of their recordings, and whether the limit is reached."""

    def __init__(self, turns, audio_seconds, writes, replies_open):
        self.turns = turns
        self.audio_seconds = audio_seconds
        self.writes = writes
        # Replies of Loore's under the person's writes that did not fail.
        self.replies_open = replies_open
        self.turn_limit = turn_limit()
        self.audio_limit = audio_limit_seconds()

    @property
    def reached(self):
        return (self.turns >= self.turn_limit
                or self.audio_seconds >= self.audio_limit)

    @property
    def turns_left(self):
        return max(0, self.turn_limit - self.turns)

    def as_json(self):
        return {"turns": self.turns, "turn_limit": self.turn_limit,
                "turns_left": self.turns_left,
                "audio_minutes": round(self.audio_seconds / 60.0, 1),
                "audio_minute_limit": self.audio_limit // 60,
                "limit_reached": self.reached}


_FAILED = ("failed", "cancelled")


def _reflection_roots(user, current_root_id=None):
    """Every first-reflection thread root of the account (its own, under
    the reflection's prompt), deleted ones included: the limit counts the
    person's turns and recorded time in all of them, so it is counted per
    account, whatever happens to one thread."""
    from sqlalchemy import and_, or_
    from backend.utils.cohort import REFLECTION_KEY
    ids = {i for (i,) in db.session.query(Node.id).filter(
        Node.prompt_key == REFLECTION_KEY,
        Node.parent_id.is_(None),
        or_(Node.human_owner_id == user.id,
            and_(Node.human_owner_id.is_(None), Node.user_id == user.id)))}
    if current_root_id:
        ids.add(current_root_id)
    return sorted(ids)


def _thread_rows(root_ids):
    """The nodes below *root_ids* (deleted ones included), as metadata
    rows. Ids, types, owners, statuses and times only."""
    if isinstance(root_ids, int):
        root_ids = [root_ids]
    if not root_ids:
        return []
    from backend.utils.thread_tree import subtree_walk
    walk = subtree_walk(list(root_ids), name="free_period_reflection_walk")
    ids = [i for (i,) in db.session.query(walk.c.id).filter(
        walk.c.depth > 0).limit(MAX_REFLECTION_NODES)]
    if not ids:
        return []
    return db.session.query(
        Node.id, Node.parent_id, Node.node_type, Node.user_id,
        Node.human_owner_id, Node.origin, Node.created_at,
        Node.llm_task_status, Node.deleted_at, Node.started_from).filter(
        Node.id.in_(ids)).all()


def _rows_of(user, refl):
    return _thread_rows(_reflection_roots(user, refl.root_id))


def _opening_said_question(refl, rows):
    """Whether the thread's first message itself asked the prepared
    question (rows from before the "ask first" rule): then the person's
    turns count from their first write. Reads the first message's text
    once, when it is complete: the answer is kept on the record, a match
    (reflection_question_node_id) and no match alike
    (reflection_opening_checked_id), so no later call reads it again
    (the gate commits it: refuse_before_start)."""
    record = refl.record
    openings = sorted(
        (r for r in rows if r.parent_id == refl.root_id
         and r.node_type == "llm" and r.llm_task_status == "completed"),
        key=lambda r: r.id)
    if not openings:
        return False
    opening = openings[0]
    known = getattr(record, "reflection_question_node_id", None)
    if known:
        return known == opening.id
    if getattr(record, "reflection_opening_checked_id", None) == opening.id:
        return False
    question = refl.question
    node = db.session.get(Node, opening.id)
    said = bool(question and node is not None
                and says_question(node.get_content(), question))
    if record is not None and hasattr(record, "reflection_opening_checked_id"):
        record.reflection_opening_checked_id = opening.id
        if said:
            record.reflection_question_node_id = opening.id
        refl.wrote = True
        db.session.flush()
    return said


def _own_writes(rows, user):
    """The person's own writes among *rows* (deleted ones included), in
    the order they were made."""
    return sorted(
        (r for r in rows if r.node_type == "user" and r.origin is None
         and (r.human_owner_id or r.user_id) == user.id),
        key=lambda r: (r.created_at or datetime.min, r.id))


def _is_part(row, by_id):
    """*row* continues a long entry saved as a chain of parts
    (utils/node_split: a child by the same author, of the same type,
    created exactly PART_STEP after its parent): not a turn of its own."""
    from backend.utils.node_split import PART_STEP
    parent = by_id.get(row.parent_id)
    return bool(parent is not None and row.created_at is not None
                and parent.created_at is not None
                and parent.node_type == row.node_type
                and (parent.human_owner_id or parent.user_id)
                == (row.human_owner_id or row.user_id)
                and row.created_at == parent.created_at + PART_STEP)


def _turns(writes):
    """The person's turns: their writes, a long entry's parts counted
    once (at its first part)."""
    by_id = {w.id: w for w in writes}
    return [w for w in writes if not _is_part(w, by_id)]


def _unit(turn):
    """What a turn is counted as: itself, or the live conversation it was
    said in (utils/reflection_live): from Record to Stop is one turn."""
    from backend.utils.live_call import ENTRY_MARK
    mark = turn.started_from or ""
    return mark if mark.startswith(ENTRY_MARK) else turn.id


def _count(turns, said):
    """How many of the person's *turns* count: all of them when the first
    message itself asked the question (*said*), else those after the first
    one, which answers "are you ready?"."""
    return len({_unit(turn) for turn in (turns if said else turns[1:])})


def _chain_head(row, by_id):
    """The first part of the chain *row* belongs to (itself when none)."""
    seen = 0
    while _is_part(row, by_id) and seen < MAX_REFLECTION_NODES:
        row = by_id[row.parent_id]
        seen += 1
    return row


def _turn_began(head, by_id):
    """When the turn whose entry begins at *head* began: the time of the
    node the entry answers (Loore's reply, the first message, or the
    root), else the entry's own."""
    parent = by_id.get(head.parent_id)
    began = parent.created_at if parent is not None else None
    if began is None and head.parent_id is not None:
        began = db.session.query(Node.created_at).filter(
            Node.id == head.parent_id).scalar()
    return began or head.created_at


def recorded_seconds(user, since, until=None, pending=True):
    """Seconds of the person's recordings in the first reflection, from
    records they cannot remove: the transcription cost rows of the account
    since *since* (the invitation's acceptance; before the start every
    transcription of the account is the reflection's, the gate allows no
    other), before *until* when given, and, with *pending*, the audio
    stored or queued and not yet recorded as cost, as the recording limits
    count it (recording_limits.pending_audio_seconds)."""
    from sqlalchemy import func
    from backend.models import APICostLog
    from backend.utils.recording_limits import pending_audio_seconds
    query = db.session.query(func.coalesce(
        func.sum(APICostLog.audio_duration_seconds), 0.0)).filter(
        APICostLog.user_id == user.id,
        APICostLog.request_type == "transcription")
    if since is not None:
        query = query.filter(APICostLog.created_at >= since)
    if until is not None:
        query = query.filter(APICostLog.created_at < until)
    seconds = float(query.scalar() or 0.0)
    if pending:
        seconds += pending_audio_seconds(user.id)
    return seconds


def reflection_usage(user, refl=None, rows=None, exclude_id=None,
                     before_id=None):
    """Usage of *user*'s first reflection, or None without one: the
    person's turns in every first-reflection thread of the account
    (_reflection_roots), so a thread made again starts where the last one
    ended, and their recorded time (recorded_seconds). Turns: every write
    after their first, which answers "are you ready?" (all of them when
    the first message itself asked the question); the count only grows. A
    long entry's parts are one turn. Deleted writes count: they were made.
    *exclude_id*: a reply left out (the one whose own run is being asked
    about). *before_id*: the usage as it stood when the turn of that
    write began: turns before its entry (its first part; ids grow with
    time), and recorded time up to the node the entry answers, so the
    recording that makes the turn (logged before its entry exists) is not
    counted against the turn's own reply: the turn that crosses the
    recorded time gets the reply that closes the reflection."""
    refl = refl or first_reflection(user)
    if refl is None:
        return None
    root_ids = _reflection_roots(user, refl.root_id)
    if rows is None:
        rows = _thread_rows(root_ids)
    since = getattr(refl.record, "claimed_at", None)
    until = None
    if before_id is not None:
        by_id = {r.id: r for r in rows}
        head = by_id.get(before_id)
        if head is not None:
            head = _chain_head(head, by_id)
            # An entry of a live conversation: the turn began with it.
            head = min((r for r in rows if _unit(r) == _unit(head)),
                       key=lambda r: r.id)
            before_id = head.id
            until = _turn_began(head, by_id)
        rows = [r for r in rows if r.id < before_id]
    writes = _own_writes(rows, user)
    replies = [r for r in rows if r.node_type == "llm"
               and r.human_owner_id == user.id and r.id != exclude_id]
    turns = _turns(writes)
    counted = _count(turns, _opening_said_question(refl, rows))
    audio = recorded_seconds(user, since, until=until,
                             pending=before_id is None)
    write_ids = {w.id for w in writes}
    replies_open = sum(1 for r in replies if r.parent_id in write_ids
                       and r.llm_task_status not in _FAILED)
    return Usage(counted, audio, len(writes), replies_open)


def turns_on_record(user, root_id, record):
    """The person's turns as the limit counts them (reflection_usage), for
    the founder's row: in every first-reflection thread of the account,
    deleted writes too, a long entry's parts once, and every write after
    their first (which answers "are you ready?"), or all of them when the
    record says the first message itself asked the question. From
    metadata and what the record kept only: no content is read (an opening
    not checked yet counts as one that did not ask)."""
    if user is None or not root_id:
        return 0
    rows = _thread_rows(_reflection_roots(user, root_id))
    turns = _turns(_own_writes(rows, user))
    openings = sorted(
        (r for r in rows if r.parent_id == root_id and r.node_type == "llm"
         and r.llm_task_status == "completed"), key=lambda r: r.id)
    said = bool(openings and getattr(
        record, "reflection_question_node_id", None) == openings[0].id)
    return _count(turns, said)


def note_limit_reached(user, refl, usage):
    """Keep the time the limit was first reached (the founder's funnel).
    Does not commit."""
    record = refl.record if refl is not None else None
    if (usage is not None and usage.reached and record is not None
            and hasattr(record, "reflection_limit_at")
            and record.reflection_limit_at is None):
        record.reflection_limit_at = _now()
        db.session.flush()


def failed_replies(rows, user, reply_id=None):
    """Loore's replies in the account's first reflections that failed or
    were cancelled after their call was billed (deleted ones included,
    *reply_id* left out): a conversation cost row of the reply
    ("node:<id>") with a cost. A failure that cost nothing (an outage, a
    refusal for an account reason, a 429) is not counted, nor is a reply of
    a live conversation that was taken back because the person went on
    (those have a bound of their own, utils/reflection_live). One query,
    only when a reply failed."""
    from backend.utils.live_call import ENTRY_MARK
    live = {r.id for r in rows if (r.started_from or "").startswith(
        ENTRY_MARK)}
    failed = [r.id for r in rows if r.node_type == "llm"
              and r.human_owner_id == user.id and r.id != reply_id
              and r.llm_task_status in _FAILED
              and not (r.deleted_at is not None and r.parent_id in live)]
    if not failed:
        return 0
    from backend.models import APICostLog
    refs = [f"node:{i}" for i in failed]
    return db.session.query(APICostLog.request_ref).filter(
        APICostLog.request_ref.in_(refs),
        APICostLog.cost_microdollars > 0).distinct().count()


def reflection_caps(user_id, node_id):
    """The length cap (ReflectionCaps) for a reply under *node_id* in the
    first reflection of an account held before its start, whoever offered
    the period; None for any other reply."""
    user = db.session.get(User, user_id) if user_id else None
    if user is None or not getattr(user, "free_period_source", None) \
            or not before_start(user):
        return None
    if not in_thread(first_reflection(user), node_id):
        return None
    return caps_config()


def _conversation_left_before(parent_id, rows):
    """The conversation was under its cap when the turn of the write
    *parent_id* began: measured at the node the turn's entry answers (its
    first part's parent), so the write itself, whatever path added it,
    does not count against its own reply."""
    by_id = {r.id: r for r in rows}
    head = by_id.get(parent_id)
    if head is None:
        return True
    head = _chain_head(head, by_id)
    answered = db.session.get(Node, head.parent_id) if head.parent_id \
        else None
    if answered is None:
        return True
    return conversation_tokens(answered) < caps_config().conversation


def reply_allowed(user, parent_id, reply_id=None):
    """A reply of Loore's asked for in *user*'s first reflection, before
    the start (utils/subscriptions.ai_replies_allowed with the thread).
    Replies before the start are limited to the person's own turns: only
    under the root (the first message, when it is written at the press)
    or under one of the person's own writes in the thread, at most one
    live reply under each (a reply that failed may be asked for again;
    *reply_id*, the reply itself when it exists already, as when its task
    starts, is not counted), and none under a write made once the limit
    was reached. The reply to the last turn is the one that closes the
    reflection. A long entry saved in parts is one turn: its reply goes
    under its last part only (utils/node_split.split_chain_tip, as the
    reply routes place it), whatever route asks."""
    refl = first_reflection(user)
    if refl is None or not in_thread(refl, parent_id):
        return False
    parent_id = int(parent_id)
    rows = _rows_of(user, refl)
    if failed_replies(rows, user, reply_id) >= MAX_FAILED_REPLIES:
        # Stops after repeated failures (Peter, 2026-10-06): a reply that
        # failed may be asked for again, but not without end before the
        # start; the period's own ceiling applies after it.
        return False

    def live_reply_under(pid):
        return any(r.parent_id == pid and r.node_type == "llm"
                   and r.llm_task_status not in _FAILED
                   and r.id != reply_id for r in rows)
    if parent_id == refl.root_id:
        return not live_reply_under(parent_id)
    if parent_id not in {w.id for w in _own_writes(rows, user)}:
        return False
    from backend.utils.node_split import split_chain_tip
    parent = db.session.get(Node, parent_id)
    if parent is None or split_chain_tip(parent).id != parent_id:
        return False
    if live_reply_under(parent_id):
        return False
    from backend.utils import reflection_live
    if not reflection_live.answer_allowed(user, refl, rows, parent_id,
                                          reply_id):
        return False
    before = reflection_usage(user, refl, rows=rows, exclude_id=reply_id,
                              before_id=parent_id)
    if before is None or before.reached:
        return False
    if not _conversation_left_before(parent_id, rows):
        # The length cap, where the reply is asked for and again when its
        # task runs: the turn that crosses it gets the reply that closes
        # the reflection; a turn begun with the conversation at or over it
        # (content added by any path) gets none.
        return False
    note_limit_reached(user, refl, reflection_usage(
        user, refl, rows=rows, exclude_id=reply_id))
    return True


def write_allowed(user, refl=None):
    """A new write of the person's in their first reflection, before the
    start: while its limit is not reached."""
    refl = refl or first_reflection(user)
    usage = reflection_usage(user, refl)
    if usage is None:
        return False
    if usage.reached:
        note_limit_reached(user, refl, usage)
        return False
    return True


def reflection_model(user, parent_id):
    """The model a reply in the first reflection runs on before the start:
    the one the thread's own rule gives it (utils/llm_nodes.
    pick_model_for_generation: the thread's model, else the account's),
    never another one named in the request."""
    from backend.utils.llm_nodes import pick_model_for_generation
    parent = db.session.get(Node, int(parent_id)) if parent_id else None
    return pick_model_for_generation(parent, user)


# What Loore's reply in the first reflection is told, before the start
# (the turn's notes, after the last cached part of the prompt: the
# system prompt and the conversation stay byte for byte the same).
LIMIT_NOTE_TURNS = (
    "[First reflection, before the person starts their free period: they "
    "have {left} more turns in this conversation after this one. Do not "
    "mention it; follow them.]")
LIMIT_NOTE_ONE = (
    "[First reflection, before the person starts their free period: they "
    "have one more turn in this conversation after this one. Do not "
    "mention it yet; follow them.]")
LIMIT_NOTE_LAST = (
    "[First reflection, before the person starts their free period: this "
    "is your last reply in it. Answer what they said, then close the "
    "reflection in your own words, briefly, and tell them that the rest of "
    "Loore opens when they start their free period, which they can do now. "
    "Do not end with a question.]")


def reflection_note(user_id, parent_id):
    """The note for a reply of Loore's in the first reflection of an
    account held before its start, or None (any other thread, or a period
    started). Counted with the person's write the reply answers."""
    user = db.session.get(User, user_id) if user_id else None
    if user is None or not before_start(user):
        return None
    refl = first_reflection(user)
    if refl is None or not in_thread(refl, parent_id):
        return None
    usage = reflection_usage(user, refl)
    if usage is None or usage.turns == 0 and not usage.reached:
        # Before the question: nothing counts yet.
        return None
    if usage.reached:
        return LIMIT_NOTE_LAST
    left = usage.turns_left
    if left == 1:
        return LIMIT_NOTE_ONE
    return LIMIT_NOTE_TURNS.format(left=left)


def in_first_reflection(user, node_id):
    """*node_id* is in the first reflection of *user*, held before its
    start: the paid checks of the reflection's own calls let it through
    (utils/subscriptions.in_first_reflection); the reply itself is asked
    for with its limit (reply_allowed)."""
    if user is None or node_id in (None, ""):
        return False
    if not before_start(user):
        return False
    return in_thread(first_reflection(user), node_id)


# ── The gate (D2) ───────────────────────────────────────────────────────
#
# One choke point, after the subscription gate's own open list (who am I,
# its settings, the terms, the billing routes, deleting itself, its data
# download: utils/subscriptions._OPEN_EXACT, _OPEN_PREFIXES): for an
# account held before its start (before_start) every other /api and
# /media request answers 402 ``free_period_not_started`` unless it is one
# of these, each checked against the first reflection's thread where it
# names a node, a draft or a recording session. The clients open the
# dialog on that code. A write in the thread after its limit answers the
# same code with ``reason: first_reflection_limit``.

_ALWAYS_PREFIXES = ("/api/cohort/", "/api/invitation/",
                    # The page of a person somebody wrote to: public (404
                    # while INTRODUCTIONS_V1 is off).
                    "/api/introductions/page/")
_ALWAYS_EXACT = {
    # The free period's own routes (they answer for themselves).
    ("GET", "/api/free-period"), ("POST", "/api/free-period/start"),
    # What the Voice page asks on opening (ids of the caller's own drafts
    # only), and its turn timing (ids of the caller's own nodes only).
    ("GET", "/api/drafts/interrupted"),
    ("GET", "/api/voice/timing/clock"), ("POST", "/api/voice/timing"),
    # The model list (no model call) and a prepared profile still being
    # built (a status, ProfileGenerationWatcher).
    ("GET", "/api/nodes/models"), ("GET", "/api/nodes/default-model"),
    ("GET", "/api/export/profile-progress"),
    # Glean's sources by name, each with how much is waiting there, for the
    # person's own menu: with more than one source the thread's page and
    # Voice ask for it by themselves, so a refusal would open the dialog
    # over the first reflection with nobody having pressed anything. Counts
    # only, no model call; the routes that start a glean stay closed.
    ("GET", "/api/read/sources"),
    # The voices Loore can read in (A.259): the Account page asks by itself,
    # and the choice is a setting. Stored files, no request to a provider.
    ("GET", "/api/voices"),
}
# A refused Voice turn said aloud (fixed sentences, the route's own
# checks).
_REFUSAL_CLIP = re.compile(r"^/api/voice/refusal/[^/]+\.mp3$")
# A voice's sample: a stored file, the same for everyone.
_VOICE_SAMPLE = re.compile(r"^/api/voices/[^/]+\.mp3$")
# /api/nodes/<id>[/<what>]: the methods open for a node in the thread.
_NODE_CALL = re.compile(r"^/api/nodes/(\d+)(?:/([a-z-]+))?$")
_NODE_METHODS = {
    # Read; and an edit that changes nothing but withdraws the entry from
    # the AI (_put_allowed): before the start the reflection's entries
    # cannot be edited, deleted or published. The text of its prompt can
    # (_put_allowed, Peter 2026-12-18).
    None: ("GET", "PUT"),
    "resolve-quotes": ("GET",), "tts-chapters": ("GET",),
    "llm-status": ("GET",), "tts-status": ("GET",),
    "transcription-status": ("GET",), "audio": ("GET",),
    "audio-chunks": ("GET",), "audio-download": ("GET",),
    "suggested-model": ("GET",),
    # A reply asked for (create_llm_placeholder checks it, with its
    # limit) and its speech (made once: _speech).
    "llm": ("POST",), "tts": ("POST",),
}
_SSE_NODE = re.compile(r"^/api/sse/nodes/(\d+)/(tts-stream|llm-stream)$")
_VOICE_FROM_NODE = re.compile(r"^/api/voice/from-node/(\d+)$")
_DRAFT_SESSION = re.compile(
    r"^/api/drafts/streaming/([^/]+)/(claim|alive|release|audio-chunk|"
    r"finalize|transcribe-remaining|status|settings|save-as-node|discard)$")
_SSE_DRAFT = re.compile(r"^/api/sse/drafts/([^/]+)/transcription-stream$")

# A recording in the first reflection past its recorded time: refused as a
# recording past its bound is (utils/recording_limits), so the apps stop it
# and save what was taken.
AUDIO_LIMIT_TEXT = ("Your first reflection has reached its recorded time "
                    "before the free period. Everything before this is "
                    "saved.")
SPEECH_MADE_TEXT = "This entry's speech was made already."
SPEECH_FAILED_TEXT = ("This entry's speech could not be made. Before your "
                      "free period starts, it is tried again once.")
PRIVATE_TEXT = ("Before your free period starts, entries in your first "
                "reflection are private.")
ENTRY_TOO_LONG_TEXT = ("Before your free period starts, an entry in your "
                       "first reflection can be up to 100,000 characters.")
CONTENT_NOT_TEXT = "The entry's content must be text."
ONE_RECORDING_TEXT = ("Finish the recording under way first: before the "
                      "free period starts, the first reflection takes one "
                      "recording at a time.")
# The person's edit of their first reflection's prompt in the thread before
# the start (A.220, _prompt_edit_refusal).
PROMPT_TOKENS_TEXT = ("Before your free period starts, your first "
                      "reflection's prompt can hold {user_profile} and "
                      "{user_intentions} once each, and no other "
                      "placeholder.")
PROMPT_TOO_LONG_TEXT = ("This prompt is too long for what is left of your "
                        "first reflection before your free period starts. "
                        "Shorten it.")


def _body(req):
    data = req.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _saved_text(user, session_id, body):
    """The text a save of a recording as an entry would keep: the
    client's ("content"), else the text stored on the session's row
    (routes/drafts.save_as_node, ``data.get("content",
    draft.get_content())``)."""
    content = body.get("content")
    if isinstance(content, str):
        return content
    from backend.models import Draft
    draft = Draft.query.filter_by(session_id=session_id,
                                  user_id=user.id).first()
    return (draft.get_content() or "") if draft is not None else ""


def _session_parent(user, session_id):
    from backend.models import Draft
    draft = Draft.query.filter_by(session_id=session_id,
                                  user_id=user.id).first()
    return draft.parent_id if draft is not None else None


def _media_node(path):
    from backend.routes.media import _node_id_in
    parts = [p for p in path[len("/media/"):].split("/") if p]
    if len(parts) < 2:
        return None
    try:
        return _node_id_in(parts)
    except (IndexError, ValueError):
        return None


def _text_after(node, body):
    """What an edit with *body* would store as *node*'s text, with its
    language marks: what the model would be sent (routes/nodes.update_node,
    language_marks.edited). A text that route refuses for its length as it
    comes."""
    from backend.utils import language_marks
    from backend.utils.node_split import MARKED_CHAR_CAP
    text = body["content"]
    if len(text) > MARKED_CHAR_CAP:
        return text
    return language_marks.edited(node.get_raw_content(), text,
                                 body.get("base_content"))


def _same_text(node, text):
    return text.strip() == (node.get_raw_content() or "").strip()


def _put_allowed(node_id, body, refl=None):
    """An edit of an entry in the first reflection before the start: only
    one that changes nothing but takes the entry away from the AI (its AI
    usage to "none"); its text, its privacy and its prompt stay, and no
    speech is made again. The thread's prompt node (*refl*'s root) is the
    exception for its text: the person edits the reflection's prompt in
    the thread as any thread's prompt, for this thread only (Peter,
    2026-12-18; nodes.py detach_prompt); its privacy and AI usage keep the
    same rule."""
    if body.get("regenerate_tts"):
        return False
    try:
        node = db.session.get(Node, int(node_id))
    except (TypeError, ValueError):
        return False
    if node is None:
        return False
    is_prompt = (refl is not None and node.id == refl.root_id
                 and node.parent_id is None)
    if body.get("detach_prompt") and not is_prompt:
        return False
    content = body.get("content")
    if not isinstance(content, str):
        return False
    if not is_prompt and not _same_text(node, _text_after(node, body)):
        return False
    if "privacy_level" in body and body["privacy_level"] != node.privacy_level:
        return False
    if "ai_usage" in body and body["ai_usage"] not in (node.ai_usage, "none"):
        return False
    return True


def _speech(refl, node_id):
    """Speech in the first reflection before the start is made once a
    node: speech that exists is served, one being made is followed, and a
    node with none asks for its first ("open"). A run that failed may be
    asked for once more ("retry", kept on the record: a run makes only
    the parts not made yet, tasks/tts #526, so it is not paid twice);
    after that "speech_failed". A finished run is never made again
    ("speech_made")."""
    try:
        node = db.session.get(Node, int(node_id))
    except (TypeError, ValueError):
        return "closed"
    if node is None:
        return "closed"
    if node.audio_tts_url or node.tts_task_status in (
            None, "pending", "processing"):
        return "open"
    if node.tts_task_status != "failed":
        return "speech_made"
    retried = getattr(refl.record, "reflection_speech_retried", None) or []
    return "speech_failed" if node.id in retried else "retry"


def _note_retry(refl, node_id):
    """Keep that *node_id*'s failed speech was asked for again. Commits
    (the gate's, before the view)."""
    record = refl.record
    if record is None or not hasattr(record, "reflection_speech_retried"):
        return
    record.reflection_speech_retried = sorted(
        set(record.reflection_speech_retried or []) | {int(node_id)})
    db.session.commit()


def _private(body):
    """A new entry before the start stays private (no privacy level, or
    "private"): the reflection's entries are not published."""
    level = body.get("privacy_level")
    return level in (None, "", "private")


def _new_entry(ok, body, kind):
    """A new entry (a write, a recording's start, a recording saved as an
    entry): closed outside the thread; in it, refused with a sentence of
    its own when it is not private (not the dialog's)."""
    if not ok:
        return "closed", None
    if not _private(body):
        return "not_private", None
    return kind, None


def _sized(kind, body):
    """A write in the thread longer than one entry the apps send
    (node_split.NODE_CHAR_CAP, 100,000 characters) is refused before the
    start, whoever offered the period: no long entry saved in parts there
    (*kind* otherwise)."""
    if kind[0] == "closed":
        return kind
    from backend.utils.node_split import NODE_CHAR_CAP
    content = body.get("content") if hasattr(body, "get") else None
    if isinstance(content, str) and len(content) > NODE_CHAR_CAP:
        return "too_long", None
    return kind


def conversation_tokens(parent, prompt_tokens=None):
    """The conversation a reply under *parent* would read, by stored sizes
    (Node.token_count, 4 characters a token): the person's writing and
    Loore's replies on the path to it. The thread's prompt node (the
    prompt, the prepared profile and intentions, the letter) is left out
    while it is Loore's (it differs by account); once its text is the
    person's own (prompt_is_theirs: their edit, A.220) it counts like
    their writing. *prompt_tokens*: the size of a prompt text being
    checked, counted in place of the stored one. Ids and sizes only."""
    from backend.utils.thread_size import (
        MESSAGE_OVERHEAD_UNITS, _node_units, chain_for)
    chain = chain_for(parent)
    total = 0
    for n in chain.nodes:
        if getattr(n, "parent_id", None) is not None:
            total += _node_units(n)
        elif prompt_tokens is not None:
            total += prompt_tokens + MESSAGE_OVERHEAD_UNITS
        elif getattr(n, "prompt_key", None) and prompt_is_theirs(n.id):
            total += _node_units(n)
    return total


def prompt_is_theirs(root_id):
    """The text of the thread's prompt node *root_id* is the person's own:
    they edited it in the thread (a version row of the node, nodes.py), or
    it links a prompt version they saved (cohort.PERSON_PROMPT_WRITERS).
    Ids and provenance only."""
    from backend.models import NodeContextArtifact, NodeVersion, UserPrompt
    from backend.utils.cohort import PERSON_PROMPT_WRITERS
    if db.session.query(NodeVersion.id).filter(
            NodeVersion.node_id == root_id).first() is not None:
        return True
    return db.session.query(NodeContextArtifact.id).join(
        UserPrompt, UserPrompt.id == NodeContextArtifact.artifact_id).filter(
        NodeContextArtifact.node_id == root_id,
        NodeContextArtifact.artifact_type == "prompt",
        UserPrompt.generated_by.in_(PERSON_PROMPT_WRITERS)).first() \
        is not None


def _prompt_edit_refusal(user, refl, node_id, body):
    """Before the start, an edit of the text of the first reflection's
    prompt node (_put_allowed lets it through) is refused, by kind, when
    the new text holds a placeholder Loore's filled prompt does not
    (cohort.prompt_tokens_beyond: no quote, export, archive or other
    personal text comes in, and {user_profile} and {user_intentions} once
    each), or when the prompt, counted as the person's own writing, would
    take the conversation at the thread's newest node to its cap
    (caps_config().conversation). None for any other edit. Both look at the
    text that would be stored; a placeholder that shows only without the
    text's language marks counts too."""
    from backend.utils import language_marks
    from backend.utils.cohort import prompt_tokens_beyond, thread_path
    from backend.utils.node_split import MARKED_CHAR_CAP
    from backend.utils.tokens import approximate_token_count
    if refl is None:
        return None
    try:
        node = db.session.get(Node, int(node_id))
    except (TypeError, ValueError):
        return None
    content = body.get("content")
    if node is None or node.id != refl.root_id or \
            not isinstance(content, str):
        return None
    content = _text_after(node, body)
    if _same_text(node, content):
        return None
    if len(content) > MARKED_CHAR_CAP:
        return "prompt_too_long"
    if any(map(prompt_tokens_beyond,
               {content, language_marks.visible(content)})):
        return "prompt_tokens"
    tip_id, _path = thread_path(refl.root_id, user.id)
    at = db.session.get(Node, tip_id) if tip_id else node
    if conversation_tokens(at, prompt_tokens=approximate_token_count(
            content)) >= caps_config().conversation:
        return "prompt_too_long"
    return None


def _conversation_room(user, parent_id, text):
    """Before the start, in a first reflection: a write of *text* under
    *parent_id* keeps the conversation under its cap (caps_config). A
    recording's start (no text) needs the conversation under it."""
    from backend.utils.tokens import approximate_token_count
    try:
        parent = db.session.get(Node, int(parent_id))
    except (TypeError, ValueError):
        return True
    if parent is None:
        return True
    added = approximate_token_count(text) if isinstance(text, str) else 0
    return conversation_tokens(parent) + added < caps_config().conversation


def _same_id(raw, stored):
    from backend.utils.subscriptions import _same_id as same
    return same(raw, stored)


def _sent_before(user, refl, method, path, req):
    """Send pressed again after a lost answer: the entry this very request
    saved is in the thread already, and counted. The route decides by the
    same function (send_once.same_press) and may only answer with that
    entry; anything else goes on to the limits below."""
    from backend.utils import send_once
    if method != "POST":
        return False
    body = _body(req)
    m = _DRAFT_SESSION.match(path)
    if path == "/api/nodes":
        press = send_once.typed(body)
    elif m and m.group(2) == "save-as-node":
        press = send_once.recorded(body, m.group(1))
    else:
        return False
    entry = send_once.same_press(user.id, **press)
    if entry is None or not in_thread(refl, entry.id):
        return False
    send_once.answer_only(req)
    return True


def _classify(user, method, path, req):
    """("open", None); ("write", None): a new write of the person's in
    the thread, open while the limit is not reached; ("init", None): a
    recording's start there, the same and one at a time; ("chunk", None):
    a recording's audio there, while its recorded time lasts;
    ("not_private", None): a new entry there that is not private;
    ("retry", node id), ("speech_made", None), ("speech_failed", None):
    speech asked for again (_speech); or ("closed", None). Every id a
    request names is checked."""
    if path.startswith(_ALWAYS_PREFIXES) or (method, path) in _ALWAYS_EXACT:
        return "open", None
    if method == "GET" and (_REFUSAL_CLIP.match(path)
                            or _VOICE_SAMPLE.match(path)):
        return "open", None
    refl = first_reflection(user)
    if refl is None:
        return "closed", None
    if _sent_before(user, refl, method, path, req):
        return "open", None

    def inside(node_id):
        # Also a closing turn that had nothing to say, and is gone.
        from backend.utils.live_call_closing import remembered_place
        return in_thread(refl, remembered_place(node_id, user.id))

    def verdict(ok, kind="open"):
        return (kind if ok else "closed"), None

    if path.startswith("/api/call/"):
        from backend.utils import reflection_live
        is_form = req.mimetype == "multipart/form-data"
        return reflection_live.classify(
            user, refl, method, path, {} if is_form else _body(req),
            req.form if is_form else {}, inside)
    m = _NODE_CALL.match(path)
    if m:
        what, node_id = m.group(2), m.group(1)
        ok = method in _NODE_METHODS.get(what, ()) and inside(node_id)
        if ok and what is None and method == "PUT":
            body = _body(req)
            ok = _put_allowed(node_id, body, refl)
            refused = ok and _prompt_edit_refusal(user, refl, node_id, body)
            if refused:
                return refused, None
        if ok and what == "tts":
            # Not the dialog's refusals: the speech was made already, or
            # failed again.
            speech = _speech(refl, node_id)
            return (speech, node_id if speech == "retry" else None)
        return verdict(ok)
    m = _SSE_NODE.match(path)
    if m:
        return verdict(method == "GET" and inside(m.group(1)))
    m = _VOICE_FROM_NODE.match(path)
    if m:
        return verdict(method == "POST" and inside(m.group(1)))
    m = _DRAFT_SESSION.match(path) or _SSE_DRAFT.match(path)
    if m:
        session_parent = _session_parent(user, m.group(1))
        if not inside(session_parent):
            return "closed", None
        action = m.group(2) if m.re is _DRAFT_SESSION else "stream"
        body = _body(req)
        if action == "finalize":
            # The thread the turn is saved in is the session's own: a
            # Voice turn names it (one naming none would start a new
            # thread); a dictation names none or it (its entry is saved
            # under the session's parent).
            named = body.get("parent_id")
            if (body.get("label") or "").lower() == "voice":
                # A recording that ran along with a live conversation goes
                # on under its last answer, which the session's row may not
                # name yet (utils/call_recording).
                from backend.utils.live_call import linked_entry
                return verdict(named not in (None, "") and (
                    _same_id(named, session_parent)
                    or inside(named)
                    and linked_entry(m.group(1), user.id) is not None))
            return verdict(named in (None, "")
                           or _same_id(named, session_parent))
        if action == "save-as-node":
            # A recording saved as an entry: its text is the client's
            # ("content", an edited transcript) or the text stored on its
            # row, which the form's autosave can write too (POST
            # /api/drafts reaches a completed session's row). Either is
            # measured: the same size limit and length cap as any write.
            if "content" in body and not isinstance(body["content"], str):
                return "content_not_text", None
            kind = _new_entry(True, body, "save")
            if kind[0] == "save":
                text = _saved_text(user, m.group(1), body)
                kind = _sized(kind, {"content": text})
                if kind[0] == "save":
                    return "save", session_parent
            return kind
        if action == "audio-chunk":
            return "chunk", None
        if action == "settings":
            # Chosen for the entry its text becomes (A.245).
            return _new_entry(True, body, "open")
        return "open", None
    if path == "/api/nodes" and method == "POST":
        # A text write in the thread (an audio file is craft mode's, and
        # stays closed).
        body = _body(req) if req.is_json else {}
        kind = _new_entry(inside(body.get("parent_id")), body, "write")
        return _sized(kind, body)
    if path == "/api/drafts/streaming/init" and method == "POST":
        body = _body(req)
        return _new_entry(inside(body.get("parent_id")), body, "init")
    if path == "/api/drafts" and method in ("GET", "POST", "DELETE"):
        values = _body(req) if method == "POST" else req.args
        named = [values.get(k) for k in ("parent_id", "node_id")
                 if values.get(k) not in (None, "")]
        kind = verdict(bool(named) and all(inside(i) for i in named))
        return _sized(kind, values) if method == "POST" else kind
    if path == "/api/voice" and method == "POST":
        # A Voice turn names its thread, and its recording (if any) was
        # made there.
        body = _body(req)
        parent = body.get("parent_id")
        ok = inside(parent)
        if ok and body.get("session_id"):
            ok = inside(_session_parent(user, str(body.get("session_id"))))
        return _sized(verdict(ok, "write"), body)
    if path == "/api/voice/availability" and method == "GET":
        return verdict(inside(req.args.get("parent")))
    if path in ("/api/voice/approval-announcement",
                "/api/tool-approvals") and method == "GET":
        return verdict(inside(req.args.get("node")))
    if path.startswith("/media/") and method == "GET":
        return verdict(inside(_media_node(path)))
    return "closed", None


def _recording_open(user):
    """A recording of the account is open: one that holds audio (the
    recording limits' count), or one just started that a tab is still
    recording into (live, utils/streaming_session), audio or not."""
    from backend.models import Draft
    from backend.utils.recording_limits import open_recordings
    from backend.utils.streaming_session import not_live_clause
    if open_recordings(user.id) > 0:
        return True
    return Draft.query.filter(
        Draft.user_id == user.id, Draft.session_id.isnot(None),
        Draft.streaming_status == "recording",
        ~not_live_clause()).first() is not None


def _audio_left(user, refl):
    usage = reflection_usage(user, refl)
    return usage is not None and usage.audio_seconds < usage.audio_limit


def refuse_before_start(user, req):
    """The gate (D2) for *user*, held before its start: None when *req*
    may go on, else its refusal. Asked by utils/subscriptions.
    refuse_not_let_in after its own open list, for the session and for
    API tokens alike."""
    from flask import jsonify as _jsonify
    path = req.path.rstrip("/") or "/"
    kind, node_id = _classify(user, req.method, path, req)
    if kind == "open":
        return None
    refl = first_reflection(user) if kind != "closed" else None
    if kind.startswith("call_"):
        from backend.utils import reflection_live
        return reflection_live.refuse(
            user, refl, kind, node_id, _body(req) if kind == "call_write"
            else {}, transcribe=req.args.get("transcribe") == "1")
    if kind in ("write", "init"):
        allowed = write_allowed(user, refl)
        if not allowed or refl.wrote:
            # The limit's time (the founder's funnel), or what was found
            # about the first message (read once).
            db.session.commit()
        if not allowed:
            return not_started_response(LIMIT_REASON, LIMIT_MESSAGE)
        # The length cap (any source): a write that would take the
        # conversation over it is refused as a turn after the limit is.
        body = _body(req)
        if not _conversation_room(user, body.get("parent_id"),
                                  body.get("content")):
            record = refl.record
            if getattr(record, "reflection_limit_at", True) is None:
                record.reflection_limit_at = _now()
                db.session.commit()
            return not_started_response(LIMIT_REASON, LIMIT_MESSAGE)
        if kind == "init" and _recording_open(user):
            return _jsonify({"error": ONE_RECORDING_TEXT,
                             "code": "too_many_recordings"}), 429
        return None
    if kind == "too_long":
        return _jsonify({"error": ENTRY_TOO_LONG_TEXT,
                         "code": "first_reflection_entry_too_long"}), 400
    if kind == "content_not_text":
        return _jsonify({"error": CONTENT_NOT_TEXT,
                         "code": "first_reflection_content_not_text"}), 400
    # Not the dialog's code: the edit form shows the sentence.
    if kind == "prompt_tokens":
        return _jsonify({"error": PROMPT_TOKENS_TEXT,
                         "code": "first_reflection_prompt_placeholders"}), 400
    if kind == "prompt_too_long":
        return _jsonify({"error": PROMPT_TOO_LONG_TEXT,
                         "code": "first_reflection_prompt_too_long"}), 400
    if kind == "save":
        m = _DRAFT_SESSION.match(path)
        content = _saved_text(user, m.group(1) if m else "", _body(req))
        if not _conversation_room(user, node_id, content):
            record = refl.record
            if getattr(record, "reflection_limit_at", True) is None:
                record.reflection_limit_at = _now()
                db.session.commit()
            return not_started_response(LIMIT_REASON, LIMIT_MESSAGE)
        return None
    if kind == "chunk":
        left = _audio_left(user, refl)
        if refl.wrote:
            db.session.commit()
        if left:
            return None
        return _jsonify({"error": AUDIO_LIMIT_TEXT,
                         "code": "recording_too_large",
                         "reason": LIMIT_REASON}), 400
    if kind == "retry":
        _note_retry(refl, node_id)
        return None
    # Not the dialog's code for these: the clients show the sentence.
    if kind == "speech_made":
        return _jsonify({"error": SPEECH_MADE_TEXT,
                         "code": "speech_made"}), 409
    if kind == "speech_failed":
        return _jsonify({"error": SPEECH_FAILED_TEXT,
                         "code": "speech_failed"}), 409
    if kind == "not_private":
        return _jsonify({"error": PRIVATE_TEXT,
                         "code": "first_reflection_private"}), 400
    return not_started_response(user=user)


def not_started_message(user):
    """The refusal's sentence before the start: an invited person's names
    the letter and the first reflection that stay open; an uninvited
    person (source "signup") has neither."""
    if getattr(user, "free_period_source", None) == SOURCE_SIGNUP:
        return NOT_STARTED_MESSAGE_UNINVITED
    return NOT_STARTED_MESSAGE


# ── After the period ended ────────────────────────────────────────────
#
# The dialog says "You can read your letter and your first reflection
# either way". An account whose period ended (state "ended") and that has no
# subscription is in the subscription gate's state "none". Its letter is
# open there already (utils/cohort.open_without_subscription: the letter's
# page and GET /api/cohort/me). Its first reflection's thread stays
# readable through the reads below, each about a node of that thread
# (its root included). Nothing else opens: a new write (text or voice), a
# reply, new speech and every other call keep the gate's
# ``no_subscription``, so no model is called for the account.

# /api/nodes/<id>[/<what>] read in the thread, GET only: the node with its
# thread, its quotes, its statuses, its recordings and the speech made
# already, and the model a reply would default to (a read of stored
# nodes; the thread page's model label asks it).
_READS_AFTER_END = (None, "resolve-quotes", "tts-chapters", "llm-status",
                    "tts-status", "transcription-status", "audio",
                    "audio-chunks", "audio-download", "suggested-model")


def ended(user):
    """The period applies to *user* and has ended (no subscription since:
    one that gives access is own access, and applies() is then False)."""
    return applies(user) and state(user) == "ended"


def reads_reflection_after_end(user, req):
    """Whether *req* (a Flask request) only reads *user*'s first
    reflection after the period ended (the comment above)."""
    if req.method not in ("GET", "HEAD") or not ended(user):
        return False
    refl = first_reflection(user)
    if refl is None:
        return False
    path = req.path.rstrip("/") or "/"
    m = _NODE_CALL.match(path)
    if m:
        return (m.group(2) in _READS_AFTER_END
                and in_thread(refl, m.group(1)))
    m = _SSE_NODE.match(path)
    if m:
        return in_thread(refl, m.group(1))
    if path.startswith("/media/"):
        return in_thread(refl, _media_node(path))
    return False


def not_started_response(reason=None, message=None, user=None):
    body = {"error": NOT_STARTED_CODE,
            "message": message or not_started_message(user)}
    if reason:
        body["reason"] = reason
    return jsonify(body), 402
