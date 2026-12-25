"""First letters (experiment, dark behind COHORT_V1).

A founder writes a letter to one person and sends them its link himself.
The page at the link needs no sign-in: it shows the letter's opening and
the part written for the person, and covers the private part. The invited
X account signs in, accepts the invitation and reads the whole letter,
then reflects in private (a thread of their own that opens with a
prepared question) or declines. Anyone else who signs in from the link
waits on the waiting list, and the founder is told. The design is in
docs/experiments/FIRST-LETTERS.md.

The names (Cohort, CohortInvitation, COHORT_V1) come from the first
cohort experiment this was split from; a cohort here is a batch of
invitations with one letter template and one free period.

What the founder gets is states and timestamps (invitation_state) and his
own letters. No code here gives anyone but the author a path to the
reflection.

This module holds what the routes share: the flag, the two access hooks
(the free period, the waiting list for someone else at a link), the
states, preparing an invited account, the letter's opening from the
template, and the reflection's prompt. Ids, usernames and timestamps,
except where a function says it reads text. The reflection's first
message and the thread made ahead in the person's account are
utils/first_reflection.py.
"""
import logging
import re
import secrets
from datetime import datetime

from sqlalchemy import event, func, or_

from backend.extensions import db
from backend.models import Cohort, CohortInvitation, Node, User, UserPrompt

logger = logging.getLogger(__name__)

REFLECTION_KEY = "cohort_first_reflection"

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# Nodes of the reflection thread walked to find where it ends (a thread of
# an evening has a few dozen).
MAX_THREAD_NODES = 2000
# The word in the cohort's letter template that becomes the invitation's
# X handle, as the founder typed it, when an invitation is made.
HANDLE_TOKEN = "[handle]"

# ── Plain sentences the routes answer with ──────────────────────────────
NOT_FOUND = "Not found"
NO_INVITATION = "You have no invitation."
NOT_OPEN = "This invitation is no longer open."
TAKEN = "This invitation was accepted from another account."
OTHER_INVITATION = "You have already accepted another invitation."
OWNER_CLAIM = "You sent this invitation. It is for someone else."
DECLINE_NOT_YOURS = ("Only the person who accepted this invitation can "
                     "decline it.")
DECLINE_NOT_FOR_YOU = ("This invitation is for someone else, so only they "
                       "can decline it.")
DECLINE_SIGN_IN = ("Sign in with X to decline this invitation: only the "
                   "person it is for can decline it.")
AI_OFF_REFLECTION = ("Your account is set to No AI, so Loore can't hold "
                     "this conversation.")


class CohortError(Exception):
    """A refused request, with the plain sentence it answers."""

    def __init__(self, message, status=400, code=None, **extra):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.extra = extra

    def response(self):
        from flask import jsonify
        body = {"error": self.message}
        if self.code:
            body["code"] = self.code
        body.update(self.extra)
        return jsonify(body), self.status


# ── The flag and the per-session memory ─────────────────────────────────

def cohort_enabled():
    try:
        from flask import current_app
        return bool(current_app.config.get("COHORT_V1", False))
    except RuntimeError:
        return False


def _cache():
    return db.session.info.setdefault("cohort", {})


def forget_cohort_cache(session=None, *_):
    """Drop what this database session remembers about invitations: after
    every flush, commit and rollback."""
    try:
        (session or db.session).info.pop("cohort", None)
    except Exception:  # noqa: BLE001 - no session, nothing remembered
        pass


def _install_cache_reset():
    from sqlalchemy.orm import Session
    for name in ("after_flush", "after_commit", "after_rollback"):
        event.listen(Session, name, forget_cohort_cache)


_install_cache_reset()


# ── States ──────────────────────────────────────────────────────────────

def is_live(inv):
    return inv is not None and inv.declined_at is None and inv.closed_at is None


def invitation_state(inv):
    """The one state the founder's line shows, from the timestamps:
    declined > closed > reflection_started > claimed > opened >
    invited."""
    if inv.declined_at:
        return "declined"
    if inv.closed_at:
        return "closed"
    if inv.reflection_started_at:
        return "reflection_started"
    if inv.claimed_at or inv.user_id:
        return "claimed"
    if inv.first_opened_at:
        return "opened"
    return "invited"


def is_claimed(inv):
    """Accepted once, by an account that may no longer exist: an
    invitation is never accepted twice."""
    return inv.user_id is not None or inv.claimed_at is not None


def public_state(inv):
    """What the page at the link may say: open, claimed, declined or
    closed."""
    if inv.declined_at:
        return "declined"
    if inv.closed_at:
        return "closed"
    if is_claimed(inv):
        return "claimed"
    return "open"


def founder_name(cohort):
    """The name the founder signs with, else the owner's username."""
    if cohort.founder_name:
        return cohort.founder_name
    owner = (db.session.get(User, cohort.owner_user_id)
             if cohort.owner_user_id else None)
    return owner.username if owner else "the founder"


# ── The letter's opening ────────────────────────────────────────────────

def opening_from_template(template, handle_as_written):
    """A new invitation's opening: the cohort's template with every
    ``[handle]`` replaced by the handle as the founder typed it (without
    a leading @, its case kept). Without a handle (local testing) the
    token stays, for the founder to edit. Reads no user content."""
    text = template or ""
    if handle_as_written:
        text = text.replace(HANDLE_TOKEN, handle_as_written)
    return text


def letter_texts_for(inv, user):
    """The parts of *inv*'s letter whose links and notes *user* (or None,
    signed out) may get preview cards for: the opening and the part for
    the person while the letter is served at the link (open), and, for
    the account that accepted it, those and the private part. Reads the
    letter."""
    if user is not None and getattr(user, "is_authenticated", False) \
            and inv.user_id is not None and inv.user_id == user.id:
        return [opening_of(inv), inv.get_letter(), inv.get_letter_private()]
    if public_state(inv) == "open":
        return [opening_of(inv), inv.get_letter()]
    return []


def opening_of(inv, cohort=None):
    """The opening the letter page shows: the invitation's own, else the
    cohort's template filled with its handle."""
    own = inv.get_opening()
    if own.strip():
        return own
    if cohort is None:
        cohort = db.session.get(Cohort, inv.cohort_id)
    return opening_from_template(cohort.about if cohort else "",
                                 inv.x_handle)


# ── The access hooks ────────────────────────────────────────────────────

def cohort_person_ids():
    """Ids of every cohort's founder and every account bound to a live
    invitation (the Prompts page lists the reflection's prompt for them).
    One query per database session."""
    cache = _cache()
    ids = cache.get("person_ids")
    if ids is None:
        owners = {uid for (uid,) in db.session.query(
            Cohort.owner_user_id).filter(Cohort.owner_user_id.isnot(None))}
        bound = {uid for (uid,) in db.session.query(
            CohortInvitation.user_id).filter(
            CohortInvitation.user_id.isnot(None),
            CohortInvitation.declined_at.is_(None),
            CohortInvitation.closed_at.is_(None))}
        ids = cache["person_ids"] = frozenset(owners | bound)
    return ids


def is_cohort_person(user_id):
    return cohort_enabled() and user_id in cohort_person_ids()


def has_live_invitation(user_id):
    """A live invitation (not declined, not closed) is bound to the
    account: the cohort's offer of a per-person free period holds
    (utils/free_period.offer_holds). One query per database session."""
    cache = _cache().setdefault("live", {})
    if user_id not in cache:
        cache[user_id] = db.session.query(CohortInvitation.id).filter(
            CohortInvitation.user_id == user_id,
            CohortInvitation.declined_at.is_(None),
            CohortInvitation.closed_at.is_(None)).first() is not None
    return cache[user_id]


def cohort_free_days(cohort):
    """The free period's length a cohort gives (#849): its own, else the
    trial's days."""
    from backend.utils.free_period import default_days
    return int(cohort.free_days or default_days()) if cohort else \
        default_days()


def free_access(user):
    """*user* is in a first-letters free period: let in with full access,
    AI included, without a card, as if its plan were set by hand
    (User.plan_set_by_hand). Since #849 the period is the person's own:
    started in the dialog, for its days (utils/free_period, state
    "running"), while its invitation is live; and after its days while
    no payment can be taken (free_period.kept_open, the Beta before the
    payment provider is live). An invitation accepted
    before #849 (no period offered to the account) keeps its cohort's
    Free until (D7): bound to a live invitation whose cohort's free_until
    is today or later, UTC. False while COHORT_V1 is off, with no
    query."""
    if not cohort_enabled() or user is None or getattr(user, "id", None) is None:
        return False
    # An account with its own active subscription (or an alpha tester's
    # free month) keeps it unchanged: its ceiling and its paid period stay
    # its own. The free period is for accounts with none.
    if (getattr(user, "subscription_grants_access", False)
            or getattr(user, "alpha_free_month_active", False)):
        return False
    cache = _cache().setdefault("free", {})
    if user.id not in cache:
        from backend.utils import free_period
        if getattr(user, "free_period_source", None):
            cache[user.id] = free_period.lets_in(user)
        else:
            today = datetime.utcnow().date()
            cache[user.id] = db.session.query(CohortInvitation.id).join(
                Cohort, Cohort.id == CohortInvitation.cohort_id).filter(
                CohortInvitation.user_id == user.id,
                CohortInvitation.declined_at.is_(None),
                CohortInvitation.closed_at.is_(None),
                Cohort.free_until.isnot(None),
                Cohort.free_until >= today).first() is not None
    return cache[user.id]


def free_access_user_ids():
    """The ids free_access is True for, as a list for a SQL ``IN`` (the
    paid-features clauses of the background jobs): the periods started
    and not ended (#849), every started one while no payment can be taken
    (free_period.kept_open: it lets the account in after its days too),
    and, for accounts offered none, the cohorts' Free until (D7). An
    account not started is never in it: nothing runs for it in the
    background before the start. Empty while COHORT_V1 is off, with no
    query."""
    if not cohort_enabled():
        return []
    from backend.utils.free_period import SOURCE_COHORT, payments_open
    now = datetime.utcnow()
    # Not ended, or kept open after its end while no payment can be taken.
    lets_in = ([User.free_period_ends_at > now] if payments_open()
               else [])
    live = [CohortInvitation.user_id.isnot(None),
            CohortInvitation.declined_at.is_(None),
            CohortInvitation.closed_at.is_(None)]
    by_date = {uid for (uid,) in db.session.query(
        CohortInvitation.user_id).join(
        Cohort, Cohort.id == CohortInvitation.cohort_id).join(
        User, User.id == CohortInvitation.user_id).filter(
        *live,
        User.free_period_source.is_(None),
        Cohort.free_until.isnot(None),
        Cohort.free_until >= now.date())}
    running = {uid for (uid,) in db.session.query(
        CohortInvitation.user_id).join(
        User, User.id == CohortInvitation.user_id).filter(
        *live,
        User.free_period_source == SOURCE_COHORT,
        User.free_period_started_at.isnot(None),
        *lets_in)}
    # The uninvited sign-up's periods that run (utils/free_period.
    # offer_holds: a started one holds while COHORT_V1 is on).
    from backend.utils.free_period import SOURCE_SIGNUP
    signup = {uid for (uid,) in db.session.query(User.id).filter(
        User.free_period_source == SOURCE_SIGNUP,
        User.free_period_started_at.isnot(None),
        *lets_in)}
    return sorted(by_date | running | signup)


def free_ceiling_start(user):
    """The free period's model-cost ceiling (the trial's,
    SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD in all) counts the spend from the
    period's start (#849: the person's Start; the first reflection before
    it does not count), or, for an invitation accepted before #849, from
    the moment the person accepted it (``claimed_at``). None when the
    account is not in a free period (free_access: also None while
    COHORT_V1 is off, and for an account whose own subscription applies),
    and for one whose plan was set by hand apart from the invitation."""
    if not free_access(user):
        return None
    # A plan set by hand apart from the invitation (alpha, pro, an alpha
    # tester's free month still to come) gives access by itself, with no
    # trial ceiling: the invitation does not add one (an invitation does
    # not make an account worse off; as for an own subscription). The
    # free period itself counts as set by hand through free_access, which
    # is not what is read here.
    if ((getattr(user, "plan", None) or "free") in User.VOICE_MODE_PLANS
            or getattr(user, "alpha_free_month_upcoming", False)):
        return None
    if getattr(user, "free_period_source", None):
        return user.free_period_started_at
    inv = invitation_for_user(user.id)
    if not is_live(inv):
        return None
    return inv.claimed_at


def first_reflection_of(user):
    """The first reflection of *user*'s live invitation, with its limit's
    record (utils/free_period.FirstReflection), once its thread exists and
    is the person's own; None otherwise. Ids; the question is read only
    when the limit looks for it."""
    from backend.utils.free_period import FirstReflection
    inv = invitation_for_user(user.id)
    if not is_live(inv) or inv.user_id != user.id:
        return None
    root = reflection_root(inv, user.id)
    if root is None:
        return None
    return FirstReflection(
        root.id,
        lambda: inv.get_first_question().strip() or DEFAULT_FIRST_QUESTION,
        inv)


def reflection_paths(user):
    """Where the web app takes a person whose free period has not started
    (#849): their letter, and their first reflection's thread at its tip
    once they opened it from the letter (else None). Ids only."""
    inv = invitation_for_user(user.id)
    if not is_live(inv) or inv.user_id != user.id:
        return None
    out = {"letter": f"/invitation/{inv.code}", "reflection": None}
    if inv.reflection_started_at:
        root = reflection_root(inv, user.id)
        if root is not None:
            tip_id, _ = thread_path(root.id, user.id)
            out["reflection"] = f"/node/{tip_id or root.id}"
    return out


SIGNUP_CAP_MESSAGE = ("You've reached the usage limit of your free period. "
                      "Write to info@loore.org about it.")


def free_cap_message(user):
    """The sentence for an account stopped by the free period's ceiling:
    it names whom to write to, never a payment (an uninvited person, who
    has no founder's letter, writes to Loore's address)."""
    from backend.utils.free_period import SOURCE_SIGNUP
    if getattr(user, "free_period_source", None) == SOURCE_SIGNUP:
        return SIGNUP_CAP_MESSAGE
    inv = invitation_for_user(user.id)
    cohort = db.session.get(Cohort, inv.cohort_id) if inv else None
    if cohort is None:
        return ("You've reached the usage limit of your free period. Write "
                "to the person who invited you about it.")
    return ("You've reached the usage limit of your free period. Write to "
            f"{founder_name(cohort)} about it.")


# The routes an account reaches before it has accepted its invitation,
# whatever its subscription or approval (the subscription gate and the
# approval gate ask these while COHORT_V1 is on).
_OPEN_EXACT = {("POST", "/api/cohort/claim"), ("GET", "/api/cohort/me"),
               # The free period's own routes (#849): they answer for
               # themselves (a period ended, or none to start).
               ("GET", "/api/free-period"),
               ("POST", "/api/free-period/start")}
_PUBLIC_PREFIXES = ("/api/invitation/",)


def open_without_subscription(method, path):
    if not cohort_enabled():
        return False
    path = path.rstrip("/") or "/"
    return (path.startswith(_PUBLIC_PREFIXES)
            or (method, path) in _OPEN_EXACT)


def open_without_approval(path):
    """The letter page's routes are public: also for a signed-in account
    still waiting for approval."""
    return cohort_enabled() and path.startswith(_PUBLIC_PREFIXES)


# ── Lookups ─────────────────────────────────────────────────────────────

def invitation_by_code(code):
    if not code or not isinstance(code, str) or len(code) > 64:
        return None
    return CohortInvitation.query.filter_by(code=code).first()


def invitation_for_user(user_id):
    """The account's invitation: a live one first, then the newest."""
    rows = (CohortInvitation.query.filter_by(user_id=user_id)
            .order_by(CohortInvitation.claimed_at.desc(),
                      CohortInvitation.id.desc()).all())
    live = [r for r in rows if is_live(r)]
    return (live or rows or [None])[0]


def owned_cohorts(user_id):
    return (Cohort.query.filter_by(owner_user_id=user_id)
            .order_by(Cohort.created_at.asc(), Cohort.id.asc()).all())


def new_code():
    return secrets.token_urlsafe(24)


def handle_as_written(raw):
    """The X handle as the founder typed it, without spaces and a leading
    @ (its case kept, for the letter's opening)."""
    return (raw or "").strip().lstrip("@").strip()


def clean_handle(raw):
    """The X handle as it is stored and compared: lowercased."""
    return handle_as_written(raw).lower()


# ── Preparing the invited person's account ──────────────────────────────

def prepare_invited_account(handle, x_lookup=False, payer_id=None):
    """Approve the X handle so that the person's X sign-in finds or
    creates an approved account: the admin whitelist's own function
    (routes/admin.whitelist_x_handle) makes the account with the handle's
    X id; an account that already holds that id is used as it is. Then
    the account is approved by hand when it is not (payments off, the
    whitelist leaves it unapproved for the pre-fill workflow). Returns
    (user, x_id, prepared): *prepared*, nobody had signed in to the
    account (prepared_accounts.is_prepared), asked before anything here
    changes it. Such an account is not given the alpha testers' month
    (convert_if_alpha): its free period comes at the acceptance
    (leave_alpha_if_prepared). Raises CohortError with the whitelist's
    answer, or for an account the admin blocked. Commits."""
    from backend.routes.admin import WhitelistRefused, whitelist_x_handle
    from backend.utils.approval import (
        approved_by_hand, counts_as_approved, is_blocked)
    try:
        user, _resolved = whitelist_x_handle(handle, x_lookup=x_lookup,
                                             payer_id=payer_id,
                                             existing_ok=True)
    except WhitelistRefused as e:
        if e.holder is None:
            body = dict(e.body)
            raise CohortError(body.pop("error"), e.status,
                              code="cohort_handle", **body)
        user = e.holder
    if user.deleted_at is not None:
        raise CohortError(f"@{user.username}'s account is being deleted.",
                          409, code="cohort_account_deleted")
    if is_blocked(user):
        raise CohortError(f"@{user.username}'s account is blocked. Unblock "
                          "it in Users first.", 409,
                          code="cohort_account_blocked")
    from backend.utils.prepared_accounts import is_prepared, leave_alpha
    prepared = is_prepared(user)
    if not counts_as_approved(user):
        # Asked before the approval, as Activate asks it: a sign-up that
        # was only waiting for approval never used Loore, so it is no
        # alpha tester, for the month or the Beta's waiting list (A.225).
        from backend.utils.approval import never_approved
        was_waiting = never_approved(user)
        user.approved = True
        user.approved_at = datetime.utcnow()
        approved_by_hand(user)
        # Not the alpha testers' month for an account nobody used
        # (convert_if_alpha asks leave_alpha itself).
        from backend.utils.subscriptions import convert_if_alpha
        convert_if_alpha(user, was_waiting=was_waiting)
    # With the Beta's rules on, an account nobody used leaves "alpha" now.
    leave_alpha(user)
    db.session.commit()
    return user, user.twitter_id, prepared


def leave_alpha_if_prepared(inv, user):
    """At the acceptance (#849, A.180): with the Beta's rules on
    (FREE_PERIODS_ENABLED or PAYMENTS_ENABLED), an account that
    nobody had signed in to when the founder added the invitation
    (``account_prepared``) and that is still on the "alpha" plan it was
    made with while payments were off, with no alpha testers' month and
    not an admin, moves to "free", so that its free period applies (an
    "alpha" plan is access of its own). Before the period is offered.
    Does not commit. Returns True when it moved."""
    from backend.utils.subscriptions import beta_rules_apply
    if not (beta_rules_apply() and inv is not None and user is not None
            and inv.account_prepared):
        return False
    if (user.plan != "alpha" or user.is_admin
            or user.alpha_free_granted_at is not None):
        return False
    user.plan = "free"
    return True


def came_in_by_invitation(user):
    """*user* came in by its invitation of the first letters (review of
    PR 916): COHORT_V1 on, a period offered by it (source "cohort"), the
    invitation live and bound to the account, and the account its own:
    nobody had signed in to it when the founder added the invitation
    (``account_prepared``), or, for an invitation from before that column,
    the account was made after the invitation (the person's sign-in from
    the letter). An account someone used before the invitation
    (``account_prepared`` false, or older than the invitation) is an
    alpha tester in use: False. Ids and times only; no query unless the
    account has a period from a letter."""
    from backend.utils.free_period import SOURCE_COHORT
    if (user is None or not cohort_enabled()
            or getattr(user, "free_period_source", None) != SOURCE_COHORT):
        return False
    inv = invitation_for_user(user.id)
    if not is_live(inv) or inv.user_id != user.id:
        return False
    if inv.account_prepared is not None:
        return bool(inv.account_prepared)
    made = getattr(user, "created_at", None)
    return bool(made is not None and inv.created_at is not None
                and made >= inv.created_at)


def leave_alpha_for_invitation(user):
    """While the Beta's rules apply (asked by the request gate,
    utils/subscriptions.refuse_not_let_in): an account on "alpha" that
    came in by its live invitation (came_in_by_invitation; it accepted
    while the rules were off, so it was made on "alpha" and nothing moved
    it) moves to "free", so its invitation's free period applies and the
    start dialog comes; never the alpha testers' month. Not an admin, not
    one given the month, not one being deleted. No query for any other
    account. Commits when it moved. Returns True then."""
    if (user is None or getattr(user, "plan", None) != "alpha"
            or getattr(user, "is_admin", False)
            or getattr(user, "alpha_free_granted_at", None) is not None
            or getattr(user, "deleted_at", None) is not None
            or not getattr(user, "free_period_source", None)):
        return False
    user = getattr(user, "_get_current_object", lambda: user)()
    if not came_in_by_invitation(user):
        return False
    user.plan = "free"
    db.session.commit()
    forget_cohort_cache()
    return True


def claim_refusal(inv, user):
    """Why *user* may not accept *inv*, as a CohortError, or None."""
    if not is_live(inv):
        return CohortError(NOT_OPEN, 409, code="cohort_not_open")
    if is_claimed(inv):
        if inv.user_id is not None and inv.user_id == user.id:
            return None
        return CohortError(TAKEN, 409, code="cohort_taken")
    cohort = db.session.get(Cohort, inv.cohort_id)
    if (cohort is not None and cohort.owner_user_id == user.id
            and not to_himself(inv, user)):
        return CohortError(OWNER_CLAIM, 409, code="cohort_owner")
    if inv.x_handle:
        handle = inv.x_handle
        if not user.twitter_id:
            return CohortError(
                f"This invitation is for @{handle}. Sign in with X as "
                f"@{handle} to accept it.", 403, code="cohort_sign_in_with_x")
        if inv.x_id:
            matches = user.twitter_id == inv.x_id
        else:
            matches = (user.twitter_handle or "").lower() == handle
        if not matches:
            return CohortError(
                f"This invitation is for @{handle}. Sign in with that X "
                "account to accept it.", 403, code="cohort_wrong_account")
    other = invitation_for_user(user.id)
    if other is not None and other.id != inv.id and is_live(other):
        return CohortError(OTHER_INVITATION, 409, code="cohort_other")
    return None


# ── Someone else at an invitation's link ────────────────────────────────
#
# Peter, 2026-11-30: anyone else who opens a link goes to the waiting list
# (as in the Alpha, but saying Beta), and the founder is told whether they
# are in the Community Archive and whether a profile exists for them. An
# account that signs in with X from an invitation's page and is not the
# one invited waits for the founder through the Alpha's own waiting list:
# not approved, held from letting itself in (``approval_hold_at``, as the
# gate's daily hold does), until the admin's Activate. The founder gets
# the existing admin notice email and finds the account in Admin ->
# Cohorts.

# The session key that carries an invitation's code through the round trip
# to X (routes/auth.login, as the referral invite's code travels).
LINK_SESSION_KEY = "cohort_link_code"
_LINK_CODE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
# How long the notice waits for the Community Archive before it says
# "unknown" (the lookup's own default can take minutes with its retries).
ARCHIVE_LOOKUP_SECONDS = 10


def remember_link_code(code):
    """A sign-in with X starts: keep *code* (an invitation's, from its
    page) for the return from X, or forget the one an earlier start in
    this browser left. Nothing while COHORT_V1 is off."""
    from flask import session
    if cohort_enabled() and isinstance(code, str) and _LINK_CODE.match(code):
        session[LINK_SESSION_KEY] = code
        # The reading record: Sign in with X pressed on the letter.
        from backend.utils.letter_tracking import record_by_code
        record_by_code(code, "sign_in_started")
    else:
        session.pop(LINK_SESSION_KEY, None)


def invitation_is_for(inv, user):
    """*inv* is *user*'s: the account it is bound to, or (before anyone
    accepted it) the X account it was made for (its X id, else its handle
    as seen at the last X sign-in). An invitation made without a handle
    (only where COHORT_ALLOW_OPEN_INVITATIONS is on) is anyone's until it
    is accepted. Ids and handles only."""
    if inv is None or user is None:
        return False
    if is_claimed(inv):
        return inv.user_id is not None and inv.user_id == user.id
    if not inv.x_handle:
        return True
    if inv.x_id:
        return bool(user.twitter_id) and user.twitter_id == inv.x_id
    return (user.twitter_handle or "").lower() == inv.x_handle


def to_himself(inv, user):
    """The founder made *inv* for his own X account, to go through a
    letter as the person it is for (Peter, 2026-12-07: "test it on
    myself"). On that invitation he is the invited person and nothing
    else: he accepts it, his openings are recorded, the page shows him
    what an invited person sees. Never an invitation without a handle."""
    return bool(inv is not None and inv.x_handle
                and invitation_is_for(inv, user))


def is_founder_of(inv, user):
    """*user* owns the cohort of *inv*, and the invitation is not one he
    made for himself (to_himself)."""
    cohort = db.session.get(Cohort, inv.cohort_id) if inv else None
    return bool(cohort is not None and user is not None
                and cohort.owner_user_id == user.id
                and not to_himself(inv, user))


def came_through(user, inv, now=None):
    """*user* came to *inv*'s page (a live invitation: not declined, not
    closed) and is not the person it is for: put them on the waiting list
    (not approved, held from letting itself in while payments are on, the
    gate's own hold), mark where they came from, and queue the founder's
    notice. Nothing for the invited account, the founder, an account
    already let in, a blocked or deleting one, or one marked before (one
    notice per account). Returns True when marked now. Commits."""
    if inv is None or user is None or not is_live(inv):
        return False
    if invitation_is_for(inv, user):
        return False
    if is_founder_of(inv, user) or user.came_through_invitation_id:
        return False
    if user.deleted_at is not None or came_through_status(user) != "waiting":
        return False
    now = now or datetime.utcnow()
    # One conditional update: of two requests at once (the page and the
    # sign-in, or a page loaded twice) one marks the account, and only
    # that one queues the notice: one notice per account, ever.
    marked = User.query.filter(
        User.id == user.id,
        User.came_through_invitation_id.is_(None)).update(
        {User.came_through_invitation_id: inv.id,
         User.came_through_at: now,
         User.approval_hold_at: func.coalesce(User.approval_hold_at, now)},
        synchronize_session=False)
    db.session.commit()
    db.session.refresh(user)
    if not marked:
        return False
    queue_came_through_notice(user.id)
    return True


def note_link_sign_in(user, code):
    """The X sign-in that *code* rode in on (routes/auth._finish_x_sign_in,
    before the sign-in is recorded): came_through for an account that is
    not the invitation's. Never raises: the sign-in goes on whatever
    happens here."""
    if not code or not cohort_enabled() or user is None:
        return False
    # The reading record: back from X, as the invited account or another.
    from backend.utils.letter_tracking import record_by_code
    record_by_code(code, "signed_in", user=user)
    try:
        return came_through(user, invitation_by_code(code))
    except Exception:  # noqa: BLE001 - never in the way of a sign-in
        logger.exception("Could not note an invitation-link sign-in "
                         "for user %s", getattr(user, "id", None))
        db.session.rollback()
        return False


def queue_came_through_notice(user_id):
    """The founder's notice, in the background: the Community Archive
    lookup must not hold up a sign-in. A queue that can't be reached is
    logged; the account still waits, and Admin -> Cohorts lists it."""
    try:
        from backend.tasks.cohort_notices import notify_came_through
        notify_came_through.delay(user_id)
    except Exception:  # noqa: BLE001 - logged; nothing else depends on it
        logger.exception("Came-through notice for user %s not queued",
                         user_id)


def archive_status(user):
    """Whether the account's X handle is in the Community Archive: True,
    False (not there, or there for another X account), or None (not
    known: no handle, no key, or the lookup failed). One lookup with a
    short time budget."""
    from backend.utils import community_archive as ca
    handle = (user.twitter_handle or "").strip()
    if not handle:
        return None
    try:
        account = ca.fetch_account(handle, timeout=ARCHIVE_LOOKUP_SECONDS)
    except Exception:  # noqa: BLE001 - "unknown", never an error
        logger.warning("Community Archive lookup failed for user %s",
                       user.id, exc_info=True)
        return None
    if account is None:
        return False
    found = str(account.get("account_id") or "")
    return not (user.twitter_id and found and found != str(user.twitter_id))


def profile_prepared(user_id):
    """A profile with text exists for the account in this Loore. Reads no
    content (the stored text's length only)."""
    from backend.models import UserProfile
    return db.session.query(UserProfile.id).filter(
        UserProfile.user_id == user_id,
        func.length(UserProfile.content) > 0).first() is not None


def send_came_through_notice(user_id, look_up=True):
    """The founder's notice about an account that came through an
    invitation's link: its X handle and Loore name, which invitation, and
    whether it is in the Community Archive and has a prepared profile.
    No content of theirs. The archive answer is kept on the account for
    Admin -> Cohorts. Returns True when the email was handed over."""
    user = db.session.get(User, user_id)
    if user is None or not user.came_through_invitation_id:
        return False
    inv = db.session.get(CohortInvitation, user.came_through_invitation_id)
    cohort = db.session.get(Cohort, inv.cohort_id) if inv else None
    in_archive = archive_status(user) if look_up else None
    user.came_through_in_archive = in_archive
    db.session.commit()
    from backend.utils.email import send_admin_came_through_notice
    send_admin_came_through_notice(
        x_handle=user.twitter_handle, username=user.username,
        cohort_name=cohort.name if cohort else None,
        invited_handle=inv.x_handle if inv else None,
        in_archive=in_archive, has_profile=profile_prepared(user.id))
    return True


def came_through_status(user):
    """"blocked" (the admin blocked it, or it is held as spam: no action
    here lets it in), "waiting" (on the waiting list), or "let_in"."""
    from backend.utils.approval import (
        counts_as_approved, held_as_spam, is_blocked)
    if is_blocked(user) or held_as_spam(user):
        return "blocked"
    return "let_in" if counts_as_approved(user) else "waiting"


def activate_came_through(user, now=None):
    """Admin -> Cohorts' Activate for an account that came through a link:
    an explicit approval by hand (as the Users tab's Activate approves),
    never a toggle, so a stale row can't turn an account off. Nothing for
    an account let in already. Refuses (CohortError) a blocked account, one
    held as spam, and one being deleted: those are the Users tab's to
    decide. Commits."""
    from backend.utils.approval import approved_by_hand
    from backend.utils.subscriptions import convert_if_alpha
    if user.deleted_at is not None:
        raise CohortError(f"@{user.username}'s account is being deleted.",
                          409, code="cohort_account_deleted")
    status = came_through_status(user)
    if status == "blocked":
        raise CohortError(f"@{user.username}'s account is blocked. Unblock "
                          "it in Users first.", 409,
                          code="cohort_account_blocked")
    if status == "let_in":
        return False
    from backend.utils.approval import never_approved
    was_waiting = never_approved(user)
    user.approved = True
    user.approved_at = now or datetime.utcnow()
    approved_by_hand(user)
    # Never approved before: the free period, not the alpha testers'
    # month, while free periods exist (subscriptions.convert_if_alpha).
    convert_if_alpha(user, was_waiting=was_waiting)
    db.session.commit()
    return True


def came_through_rows(cohort):
    """Admin -> Cohorts' "Came through an invitation link": the accounts
    that came through one of *cohort*'s links, oldest first. Names,
    times and yes/no only."""
    inv_ids = {i.id: i for i in CohortInvitation.query.filter_by(
        cohort_id=cohort.id)}
    if not inv_ids:
        return []
    users = (User.query.filter(
        User.came_through_invitation_id.in_(list(inv_ids)),
        User.deleted_at.is_(None))
        .order_by(User.came_through_at.asc(), User.id.asc()).all())
    invited = [i for i in inv_ids.values() if is_live(i)]
    rows = []
    for u in users:
        # An invitation of this cohort made for them since (an open one,
        # made without a handle, is nobody's in particular).
        mine = any(i.user_id == u.id
                   or (i.x_handle and invitation_is_for(i, u))
                   for i in invited)
        via = inv_ids[u.came_through_invitation_id]
        rows.append({
            "user_id": u.id,
            "username": u.username,
            "x_handle": u.twitter_handle,
            "came_at": u.came_through_at,
            "invitation_for": via.x_handle,
            # "waiting" | "let_in" | "blocked" (came_through_status); only a
            # waiting account is offered Activate.
            "status": came_through_status(u),
            "in_archive": u.came_through_in_archive,
            "has_profile": profile_prepared(u.id),
            "invited": mine,
        })
    return rows


# ── The private reflection ──────────────────────────────────────────────

def _plain(text):
    """Founder text put into a person's prompt never acts as a
    placeholder there: braces become parentheses."""
    return (text or "").replace("{", "(").replace("}", ")")


def personal_letter(inv):
    """The parts of the letter written for this person: the public one,
    then the private one (each only when there). Reads the letter: for
    the person's own prompt and their own page."""
    parts = [p for p in (inv.get_letter().strip(),
                         inv.get_letter_private().strip()) if p]
    return "\n\n".join(parts)


def _fill(section, values):
    """*section* with each placeholder of *values* filled, in one pass:
    text filled in for one placeholder is never searched for another."""
    pattern = re.compile("|".join(re.escape(k) for k in values))
    return pattern.sub(lambda m: values[m.group(0)], section)


# The question the reflection holds when the founder stored none (his
# default, worded as a question the model can say word for word).
DEFAULT_FIRST_QUESTION = (
    "What brought you into this moment in time, and what do you expect "
    "from, or hope for, Loore?")


def reflection_prompt_text(founder, letter_text, question="",
                           free_days=None):
    """The private reflection's prompt (backend/prompts/
    cohort_first_reflection.txt, Peter 2026-12-07): a prompt of its own,
    not the person's agentic one, with the founder's name and the letter
    written for the person filled in (their braces made plain). Its
    {user_profile} and {user_intentions} stay for the prompt layer, which
    fills them from the versions pinned on the thread's prompt node.
    *question* (DEFAULT_FIRST_QUESTION without one) is in it: the first
    message, written ahead, only asks whether the person is ready for a
    question, and the model says the question once they are (Peter,
    2026-12-08). The instruction for the first message is not in it
    (utils/first_reflection.drafting_instruction). What it says the
    free period costs (#849): *free_days* (the cohort's length) and the
    price the dialog names, while payments are on
    (utils/free_period.cost_line)."""
    from backend.utils.free_period import cost_line, default_days
    from backend.utils.prompts import load_default_prompt
    section = load_default_prompt(REFLECTION_KEY) or ""
    return _fill(section, {
        "{founder_name}": _plain(founder),
        "{invitation_letter}": _plain(letter_text),
        "{first_question}": _plain((question or "").strip()
                                   or DEFAULT_FIRST_QUESTION),
        "{free_period_cost}": cost_line(free_days or default_days()),
    })


def compose_reflection_prompt(cohort, inv):
    """The private reflection's prompt for *inv* (reflection_prompt_text
    with the cohort's founder and the invitation's letter). Reads the
    letter."""
    return reflection_prompt_text(founder_name(cohort), personal_letter(inv),
                                  inv.get_first_question(),
                                  free_days=cohort_free_days(cohort))


def reflection_prompt_version(user_id, text):
    """A prompt version of the person's own holding *text*, for the
    reflection thread's prompt node to link (so the thread renders,
    caches and pins its profile and intentions like any thread under a
    prompt; it has no tools, utils/session_helpers.TOOLLESS_PROMPT_KEYS).
    Flushes."""
    from backend.utils.prompts import PROMPT_DEFAULTS, default_prompt_hash
    version = UserPrompt(
        user_id=user_id, prompt_key=REFLECTION_KEY,
        title=PROMPT_DEFAULTS[REFLECTION_KEY]["title"],
        generated_by=LOORE_PROMPT_WRITER,
        based_on_default_hash=default_prompt_hash(REFLECTION_KEY))
    version.set_content(text)
    db.session.add(version)
    db.session.flush()
    return version


# ── The person's own edit of the reflection's prompt ────────────────────
#
# Peter, 2026-12-18: the first reflection's prompt is edited like any other
# prompt, on the Prompts page (a version of the person's own, for the
# threads made after it) and in the thread (that thread only, nodes.py
# detach_prompt). What the person sees and edits is their own filled
# prompt, never the template; the person's edit wins over Loore's text.

# The versions the person made themselves: a save on the Prompts page and
# a revert to an older version. Loore's are LOORE_PROMPT_WRITERS (a
# "Revert to default" of this prompt saves Loore's text, "cohort").
PERSON_PROMPT_WRITERS = ("user", "revert")


def bound_live_invitation(user):
    """*user*'s live invitation when the account accepted it (bound to it),
    while COHORT_V1 is on; else None. Ids and timestamps."""
    if not cohort_enabled() or user is None \
            or getattr(user, "id", None) is None:
        return None
    inv = invitation_for_user(user.id)
    if not is_live(inv) or inv.user_id != user.id:
        return None
    return inv


def may_edit_reflection_prompt(user):
    """The Prompts page lets *user* change the reflection's prompt: an
    account bound to a live invitation, whose own filled prompt it is. A
    founder sees the template and cannot change it there (no thread of
    his is made from it)."""
    return bound_live_invitation(user) is not None


def reflection_prompt_for(user):
    """The reflection's prompt as Loore makes it now for *user*'s live
    invitation (compose_reflection_prompt: their letter and their
    question filled in), the default the Prompts page offers them; None
    for an account not bound to one. Reads the letter: for the person's
    own page."""
    inv = bound_live_invitation(user)
    if inv is None:
        return None
    return compose_reflection_prompt(db.session.get(Cohort, inv.cohort_id),
                                     inv)


def reflection_prompt_tokens():
    """The tokens the prompt layer fills in Loore's filled reflection
    prompt, with how many times each stands there: the template's
    (backend/prompts/cohort_first_reflection.txt), less the ones filled
    when the prompt is made ({founder_name} and the others are no prompt
    tokens): {user_profile} and {user_intentions}, once each."""
    from collections import Counter
    from backend.utils.placeholders import has_prompt_token
    from backend.utils.prompts import load_default_prompt
    template = load_default_prompt(REFLECTION_KEY) or ""
    return Counter(t for t in re.findall(r"\{[^{}]*\}", template)
                   if has_prompt_token(t))


def prompt_tokens_beyond(text):
    """Whether *text*, a reflection prompt the person edited, holds a
    token the prompt layer would expand into more than Loore's filled
    prompt brings: a token Loore's does not hold (a quote, an export, the
    archive's tweets, the to-do list, ...) in any form, or one of Loore's
    more often than Loore's holds it (reflection_prompt_tokens). Reads
    only *text*."""
    from backend.utils.placeholders import has_prompt_token
    rest = text or ""
    for token, most in reflection_prompt_tokens().items():
        if rest.count(token) > most:
            return True
        rest = rest.replace(token, "")
    return has_prompt_token(rest)


def own_reflection_prompt(user_id, inv):
    """The version of the reflection's prompt a thread made now for *inv*
    starts from when it is the person's own (PERSON_PROMPT_WRITERS): their
    newest version of it, saved since they accepted *inv*. None when the
    newest is Loore's, when there is none, and before acceptance (an edit
    from an earlier invitation was made for another letter). Ids and
    provenance; nothing is read."""
    claimed = getattr(inv, "claimed_at", None)
    if claimed is None or getattr(inv, "user_id", None) != user_id:
        return None
    newest = (UserPrompt.query.filter_by(user_id=user_id,
                                         prompt_key=REFLECTION_KEY)
              .order_by(UserPrompt.created_at.desc(), UserPrompt.id.desc())
              .first())
    if newest is None or newest.generated_by not in PERSON_PROMPT_WRITERS \
            or (newest.created_at is not None
                and newest.created_at < claimed):
        return None
    return newest


def own_node(node, user_id):
    return (node is not None and node.deleted_at is None
            and (node.human_owner_id or node.user_id) == user_id)


def reflection_root(inv, user_id):
    """The invitation's private reflection thread root, when it is the
    person's own, alive, reflection prompt node; else None."""
    if inv is None or not inv.reflection_node_id:
        return None
    root = db.session.get(Node, inv.reflection_node_id)
    if not own_node(root, user_id) or root.get_prompt_key() != REFLECTION_KEY:
        return None
    return root


def thread_path(root_id, user_id):
    """(tip id, [ids from below the root down to the tip]) of the
    reflection thread: the tip is its newest alive node of the person's
    own (their messages and the AI replies they asked for), the path the
    nodes that lead to it. (None, []) for a thread with nothing below its
    root. Ids only."""
    from backend.utils.thread_tree import subtree_walk
    walk = subtree_walk([root_id], name="cohort_reflection_walk")
    rows = (db.session.query(walk.c.id, walk.c.parent_id, walk.c.user_id,
                             walk.c.human_owner_id, walk.c.deleted_at,
                             walk.c.created_at, walk.c.depth)
            .limit(MAX_THREAD_NODES).all())
    parent = {r.id: r.parent_id for r in rows}
    candidates = [r for r in rows if r.depth > 0 and r.deleted_at is None
                  and (r.human_owner_id or r.user_id) == user_id]
    if not candidates:
        return None, []
    tip = max(candidates, key=lambda r: (r.created_at or datetime.min, r.id))
    path, current = [], tip.id
    for _ in range(MAX_THREAD_NODES):
        if current is None or current == root_id:
            break
        path.append(current)
        current = parent.get(current)
    path.reverse()
    return tip.id, path


# ── A deleted account ───────────────────────────────────────────────────

# What the rows of every column naming an account (a foreign key into
# user) are to the delete button under a declined invitation
# (holds_own_things; Peter, 2026-12-08: at once only when the account
# holds nothing of the person's own):
#   OWN       the person's own: any row of theirs counts (own_rows).
#   RULE      the person's own or prepared, told apart by a rule of the
#             row: entries, their versions and the profile and artifact
#             versions (letter_drafts._writing_of_a_person: not a
#             pre-filled tweet, not the thread made ahead before they
#             opened it, a version a person wrote, any artifact but the
#             intentions); prompts (_own_prompt: not Loore's).
#   PREPARED  written by preparing the account (a bundle load, the letter
#             screen, the first message) or made by a model from its
#             entries.
#   RECORD    records about the account: costs, limits, reads,
#             notifications, a rename, the founder's invitation, a
#             referral that names it as the one invited.
# Every such column must be here (tests/test_cohort.py fails otherwise),
# so a table added later is classified when it is added. Not foreign
# keys, so not here: user_data_purge (an active job refuses the deletion
# at once, may_delete_at_once), sign_in_link and poll.audience_user_ids
# (records). The user row's own payment columns: _paid_on_record.
OWN, RULE, PREPARED, RECORD = "own", "rule", "prepared", "record"
ACCOUNT_COLUMNS = {
    "api_token.user_id": OWN,
    "checkout_session.user_id": OWN,
    # Circles: the circles they made and the people they chose not to see.
    "circle.user_id": OWN,
    "circle_mute.user_id": OWN,
    # The clipper's one-time Connect code (A.175): the person pressed
    # Connect, signed in, as for a token (api_token above).
    "clipper_connect_code.user_id": OWN,
    "cohort.owner_user_id": OWN,
    # An inferred intention the person deleted on their page.
    "deleted_intention.user_id": OWN,
    "discount_code.created_by_id": OWN,
    "discount_code_attempt.user_id": OWN,
    "discount_redemption.user_id": OWN,
    "draft.user_id": OWN,
    # Errands (A.240): each one began with a press or a yes of the person.
    "errand.user_id": OWN,
    "external_account.user_id": OWN,
    # Saved references: a clip, an uploaded PDF, imported or synced
    # bookmarks, a Community Archive fetch, a Glean pick. Preparing an
    # account writes none.
    "external_item.user_id": OWN,
    "external_item_embedding.user_id": OWN,
    "feed_pick.user_id": OWN,
    # Introductions (INTRODUCTIONS_V1): only the person asks for them.
    "introduction.user_id": OWN,
    "introduction_card.user_id": OWN,
    "introduction_search.user_id": OWN,
    # What the person asked for and what they said about a version of it
    # (FIX_REQUESTS_V1): each row is an act of theirs.
    "fix_answer.user_id": OWN,
    "fix_request.user_id": OWN,
    "invite.inviter_id": OWN,
    "node.pinned_by": OWN,
    # Their own Home page: what it keeps, and one asked for.
    "own_home.user_id": OWN,
    "own_home_proposal.user_id": OWN,
    "poll.created_by": OWN,
    "poll_response.user_id": OWN,
    # Read marks, opens and verdicts on references.
    "reference_action.user_id": OWN,
    "referral.inviter_id": OWN,
    "share_draft.user_id": OWN,
    # Share suggestions (SHARE_SUGGEST_V1): only the person asks for them.
    "share_look.user_id": OWN,
    "share_suggestion.user_id": OWN,
    "trial_card.user_id": OWN,
    "user_feedback.user_id": OWN,
    "user_todo.user_id": OWN,
    # Your year (YEAR_V1): made only at the person's press, with their
    # corrections in it.
    "year_review.user_id": OWN,
    "node.user_id": RULE,
    "node.human_owner_id": RULE,
    "user_artifact.user_id": RULE,
    "user_profile.user_id": RULE,
    "user_prompt.user_id": RULE,
    "first_message_draft.user_id": PREPARED,
    "letter_draft.user_id": PREPARED,
    "node_embedding.user_id": PREPARED,
    "prefill_bundle_load.user_id": PREPARED,
    "prefill_bundle_node_map.user_id": PREPARED,
    "profile_blocked_range.user_id": PREPARED,
    "user_recent_context.user_id": PREPARED,
    "api_cost_log.user_id": RECORD,
    "artifact_view.user_id": RECORD,
    "billing_request.user_id": RECORD,
    "changelog_read_state.user_id": RECORD,
    # Circles: what other people did about the account: a place in their
    # circle, its name on their entry, their choice not to see it, a note
    # about something the account shared (the entry itself is the node
    # columns above).
    "circle_member.user_id": RECORD,
    "circle_mute.muted_user_id": RECORD,
    # A thread Loore opened for two people (utils/thread_of_two).
    "thread_of_two.first_user_id": RECORD,
    "thread_of_two.second_user_id": RECORD,
    "node_reader.user_id": RECORD,
    "user_notification.actor_user_id": RECORD,
    "cohort_invitation.user_id": RECORD,
    # Which private copy was made and when; there is none without a
    # request (fix_request above).
    "fix_copy.user_id": RECORD,
    # An intentions run an admin or the letter screen started (A.167):
    # ids, dates, counts, model ids and sentences; its list is a version
    # of the intentions artifact (user_artifact above).
    "intentions_run.user_id": RECORD,
    # What Loore found for the account's X id before asking whether to
    # fill it (A.202, utils/prefill_offer): codes, counts and times; what
    # a Yes brought in is the node columns above.
    "prefill_offer.user_id": RECORD,
    # Shown to somebody else in an introduction, for what they published
    # (share_draft above).
    "introduction.other_user_id": RECORD,
    "referral.friend_id": RECORD,
    # An uninvited person's first question (utils/signup_reflection):
    # ids and times; its thread is the node columns above.
    "signup_reflection.user_id": RECORD,
    # What is remembered of a recording for the pieces of it that still come
    # (A.247): ids, digests, settings and times; the recording itself is the
    # draft and node columns above.
    "streaming_piece.user_id": RECORD,
    "streaming_recording.user_id": RECORD,
    "user_notification.user_id": RECORD,
    "username_history.user_id": RECORD,
}


def _paid_on_record(user):
    """A payment on the user row: a Stripe customer or subscription, in
    any state (ended ones included)."""
    return bool(user.stripe_customer_id or user.stripe_subscription_id
                or (user.subscription_status or "none") != "none")


def own_rows(user_id, first=True):
    """The OWN columns of ACCOUNT_COLUMNS with a row of *user_id*, as
    "table.column"; with *first*, the first one found only. Exists checks
    on ids; the caller decides about hidden rows."""
    found = []
    for key, kind in ACCOUNT_COLUMNS.items():
        if kind != OWN:
            continue
        table, column = key.split(".")
        col = db.metadata.tables[table].c[column]
        if db.session.query(col).filter(col == user_id).first() is not None:
            found.append(key)
            if first:
                break
    return found


def _own_prompt(user_id):
    from backend.models import UserPrompt
    return db.session.query(UserPrompt.id).filter(
        UserPrompt.user_id == user_id,
        UserPrompt.generated_by.notin_(LOORE_PROMPT_WRITERS),
    ).first() is not None


def holds_own_things(user):
    """Whether *user*'s account holds anything of the person's own, beyond
    what Loore prepared for the letter from their public tweets (the
    profile, the intentions, the tweets, a thread made ahead that they
    never answered, which "Not for me" removes), by ACCOUNT_COLUMNS: an
    entry they wrote, recorded or edited (deleted ones included; the
    nodes of a thread made ahead count once they opened it), a profile or
    intentions version they wrote, any other artifact, a prompt of their
    own, any row of an OWN table (a draft, a to-do list, a saved
    reference, a read mark or verdict, an API token, feedback, a poll
    answer, a connected X, a payment, an invite they sent...), or a
    payment on the user row. Rows a waiting "Delete all my content" hides
    count too (they are still the person's, and restorable). Metadata
    only: ids, provenance and the columns that say who made a row;
    nothing is decrypted or read. The delete button under a declined
    invitation deletes at once only without any (Peter, 2026-12-08)."""
    from backend.utils import letter_drafts as ld
    from backend.utils.hidden_rows import including_hidden_rows
    with including_hidden_rows():
        return bool(
            _paid_on_record(user)
            or own_rows(user.id)
            or _own_prompt(user.id)
            or ld._writing_of_a_person(user.id, made_ahead_node_ids(user)))


def declined_by(inv, user):
    """*inv* is declined and is *user*'s own: the X account it was made
    for, or the account that accepted it. An invitation without a handle
    (local testing only) counts only for the account that accepted it,
    not for anyone at its link."""
    return (inv is not None and user is not None
            and inv.declined_at is not None
            and invitation_is_for(inv, user)
            and (bool(inv.x_handle) or inv.user_id == user.id))


def may_delete_at_once(inv, user):
    """The page's delete button under a declined invitation deletes the
    account at once, with no days to undo it (Peter, 2026-12-08): the
    invitation is declined and the account's own (declined_by), the
    account has no email address (as the Account page's deletion, an
    account with one confirms from an emailed link, so it gets that
    deletion), no deletion of its data waits or runs (a waiting "Delete
    all my content" can still be undone; the Account page's deletion
    takes it over with its days, and refuses while one runs), and it
    holds nothing of the person's own (holds_own_things). Asked again by
    the route at the press."""
    from backend.utils.user_purge import active_job
    return (declined_by(inv, user)
            and not user.email
            and active_job(user.id) is None
            and not holds_own_things(user))


def close_for_deleted_account(user_id, now=None, x_id=None):
    """The account bound to these invitations, or the account they were
    made for (its X id), is being deleted
    (account_deletion.delete_identity): each live one is closed, so it can
    never be accepted again, and the letter written for the person is
    emptied on every one of them, declined ones included (Peter,
    2026-12-07). What stays is the least that says not to write to this
    person again: the X handle, the X id and the times. Returns how many
    were closed. The caller commits."""
    now = now or datetime.utcnow()
    whose = [CohortInvitation.user_id == user_id]
    if x_id:
        whose.append(CohortInvitation.x_id == str(x_id))
    whose = or_(*whose)
    closed = CohortInvitation.query.filter(
        whose,
        CohortInvitation.declined_at.is_(None),
        CohortInvitation.closed_at.is_(None)).update(
        {CohortInvitation.closed_at: now}, synchronize_session=False)
    # The first message goes with the letter; the thread made ahead in the
    # account goes with the account's own nodes (its purge).
    CohortInvitation.query.filter(whose).update(
        {CohortInvitation.opening: None,
         CohortInvitation.letter: None,
         CohortInvitation.letter_private: None,
         CohortInvitation.first_question: None,
         CohortInvitation.first_message: None,
         CohortInvitation.reflection_node_id: None,
         CohortInvitation.reflection_reply_node_id: None,
         CohortInvitation.reflection_question_node_id: None,
         CohortInvitation.reflection_opening_checked_id: None,
         CohortInvitation.reflection_speech_retried: None},
        synchronize_session=False)
    db.session.flush()
    return closed


# The prompt versions a first reflection made ahead saves in the person's
# account (reflection_prompt_version): Loore's, never a person's.
LOORE_PROMPT_WRITER = "cohort"
# Every prompt version that is Loore's in any account: a job's copy of the
# file defaults, and the first reflection made ahead.
LOORE_PROMPT_WRITERS = ("default", LOORE_PROMPT_WRITER)


def made_ahead_node_ids(user):
    """The ids of the first reflection threads made ahead in *user*'s
    account (a User, or its id) for an invitation its person has not
    opened yet (the prompt node and the reply with the first message;
    utils/first_reflection): Loore's, not the account's own writing or a
    sign that someone used it, wherever that is asked (the letter screen's
    privacy rule, the bundle load's own-writing rule, the public-only
    rule of profile builds and their private mark, the unclaimed
    accounts' signals, prepared accounts' writing). Ids only."""
    if not hasattr(user, "id"):
        user = db.session.get(User, user)
        if user is None:
            return set()
    whose = [CohortInvitation.user_id == user.id]
    if user.twitter_id:
        whose.append(CohortInvitation.x_id == str(user.twitter_id))
    rows = db.session.query(CohortInvitation.reflection_node_id,
                            CohortInvitation.reflection_reply_node_id).filter(
        or_(*whose), CohortInvitation.reflection_started_at.is_(None))
    return {i for row in rows for i in row if i}


# ── Loore's own message in a thread ─────────────────────────────────────
#
# A first reflection's first message is made ahead from the founder's text
# (utils/first_reflection.make_reply): an AI reply in the thread, stored
# with the model the thread's next reply runs on (llm_model, and that
# model's account as its author), though no model wrote it when it was
# shown. Those stay as stored: the thread's next reply is chosen from them
# (utils/llm_nodes.resolve_chat_model reads the nearest earlier AI reply),
# so the person's model is never changed. Only the label the clients show
# is Loore's: they show "Loore" for a node marked ``by_loore``.

def loore_message_ids(owner_id):
    """The ids of the first messages made ahead in *owner_id*'s first
    reflections. One query per owner and database session."""
    cache = _cache().setdefault("loore_messages", {})
    if owner_id not in cache:
        cache[owner_id] = {i for (i,) in db.session.query(
            CohortInvitation.reflection_reply_node_id).filter(
            CohortInvitation.user_id == owner_id,
            CohortInvitation.reflection_reply_node_id.isnot(None))}
    return cache[owner_id]


def by_loore_fields(node):
    """``{"by_loore": True}`` for a message Loore prepared (above) and for
    the entry Loore opened a thread of two with (utils/thread_of_two), else
    nothing: the key only where it applies, so every other node's JSON is
    as it was."""
    from backend.utils.thread_of_two import is_opening
    if is_opening(node):
        return {"by_loore": True}
    if node is None or node.node_type != "llm" or not node.human_owner_id:
        return {}
    if node.id in loore_message_ids(node.human_owner_id):
        return {"by_loore": True}
    # The question a thread from the person's own Home page opens with.
    from backend.utils.own_home import is_question
    if is_question(node):
        return {"by_loore": True}
    return {}


def _reflection_texts_of(user_id, x_id):
    whose = [CohortInvitation.user_id == user_id]
    if x_id:
        whose.append(CohortInvitation.x_id == str(x_id))
    return CohortInvitation.query.filter(or_(*whose))


def reflection_texts_count(user_id, x_id=None):
    """How many invitations of the account (bound to it, or made for its
    X id) still hold a first message or a question: what
    forget_reflection_texts empties (the purge's dry run and its check
    that nothing is left)."""
    return _reflection_texts_of(user_id, x_id).filter(or_(
        CohortInvitation.first_message.isnot(None),
        CohortInvitation.first_question.isnot(None))).count()


def forget_reflection_texts(user_id, x_id=None):
    """The person's content is being deleted ("Delete all my content" or
    the account's deletion, at its purge; utils/user_purge): the first
    message of their reflection and the question it asks (Peter,
    2026-12-07: they hold the person's personal information) are emptied
    on every invitation bound to the account or made for its X id, the
    letter itself stays the founder's. The ids of a thread made ahead that
    the purge took are cleared. Returns how many invitations held a first
    message or a question. The caller commits."""
    rows = _reflection_texts_of(user_id, x_id).all()
    emptied = 0
    for inv in rows:
        if inv.first_message is not None or inv.first_question is not None:
            emptied += 1
        inv.first_message = None
        inv.first_question = None
        for column in ("reflection_node_id", "reflection_reply_node_id",
                       "reflection_question_node_id",
                       "reflection_opening_checked_id"):
            node_id = getattr(inv, column)
            if node_id and db.session.get(Node, node_id) is None:
                setattr(inv, column, None)
    db.session.flush()
    return emptied


# ── The signed-in user's payload ────────────────────────────────────────

def user_fields(user):
    """The current-user payload's ``cohort`` (COHORT_V1 only; no key while
    it is off, which also tells the web app the flag is off): for an
    account bound to a live invitation, what the profile banner and
    the way back after a failed opening need; else None."""
    if not cohort_enabled() or user is None:
        return {}
    inv = invitation_for_user(user.id)
    if not is_live(inv):
        return {"cohort": None}
    return {"cohort": {
        "role": "invited",
        # The person's own letter page (/invitation/<code>): the way back
        # to it after a failed opening.
        "code": inv.code,
        **profile_banner_fields(inv, user),
    }}


def profile_banner_fields(inv, user):
    """``profile_seen`` and ``profile_banner`` of the current user's
    ``cohort`` (Peter, 2026-12-01): an account that accepted an invitation
    and has a prepared profile is asked once, after its first reflection,
    whether it has seen it; the question goes for good once the profile
    page is opened or it is dismissed. ``profile_seen`` is False while
    the profile page visit still counts (the page reports it);
    ``profile_banner`` says to show the banner now. Reads no content (the
    profile's length)."""
    if inv is None or not is_claimed(inv) or inv.user_id != user.id:
        return {"profile_seen": True, "profile_banner": False}
    if inv.profile_banner_done_at is not None or not profile_prepared(
            user.id):
        return {"profile_seen": True, "profile_banner": False}
    return {"profile_seen": False,
            "profile_banner": bool(inv.reflection_started_at)}
