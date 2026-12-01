"""The first cohort (experiment, dark behind COHORT_V1).

A founder invites a few people in person. Each gets a letter at a link
that needs no sign-in, signs in with X, is interviewed by Loore in a
private thread of their own, and may send the founder a report drafted
from it: their own node, shared with the founder alone through Circles.
After a call the founder admits them; Loore then keeps one circle for
the group, the founder's, holding the members and the founder, which
every one of them may share with, so "share with the group" is a normal
Circles share. The story is in
docs/experiments/FIRST-COHORT.md, the build in FIRST-COHORT-SPEC.md, the
routes in FIRST-COHORT-API.md.

What the founder gets is states and timestamps (invitation_state). No
code here gives anyone but the author a path to the interview or to a
report that was not sent: the report reaches the founder only through
the Circles audience the person sets by pressing Send.

This module holds what the routes and the draft task share: the flag,
the two access hooks (Circles for cohort people, the free period), the
states, preparing an invited account, the interview's prompt and its
transcript, the group's circle, and the group page's entries. Ids,
usernames and timestamps, except where a function says it reads text.
"""
import logging
import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import event, func

from backend.extensions import db
from backend.models import (
    Circle, CircleMember, Cohort, CohortInvitation, Node, NodeCircle, User,
    UserPrompt,
)

logger = logging.getLogger(__name__)

INTERVIEW_KEY = "cohort_interview"
REFLECTION_KEY = "cohort_first_reflection"
REPORT_KEY = "cohort_report"
INTRO_KEY = "cohort_intro"

# ── Heuristics (named in docs/experiments/FIRST-COHORT-PR.md) ───────────
# Entries the group page lists (the spec's number).
PAGE_ENTRIES = 50
# A member admitted later also reads what members shared with the group
# before, the earlier members' introductions included: the group is the
# audience its members chose when they shared (decided by the
# coordinator for Peter to object to; the spec and Peter's Circles
# default of 2026-11-11 said only entries shared from then on). Only the
# circles Loore keeps for a cohort use this; a person added to an
# ordinary circle by its owner still reads new entries only unless the
# owner chooses otherwise.
NEW_MEMBERS_READ_EARLIER_ENTRIES = True
# Nodes of the interview thread walked to find where it ends (a thread of
# about twenty minutes has a few dozen).
MAX_THREAD_NODES = 2000

# A draft still "pending" or "processing" this long after it was asked
# for reads as failed: the worker died (a deploy restarts the workers, and
# a task is not run again), and the person can ask again. The model call
# takes up to about a minute; ten covers a queue behind other replies.
DRAFT_STALE_AFTER = timedelta(minutes=10)

# Task statuses of the two drafts (report_task_status, intro_task_status).
PENDING, PROCESSING, DONE, FAILED = "pending", "processing", "done", "failed"
NOTHING = "nothing_to_draft"
RUNNING = (PENDING, PROCESSING)
# Each status column and the column holding when its draft was asked for.
STARTED_AT = {"report_task_status": "report_task_started_at",
              "intro_task_status": "intro_task_started_at"}

# Round 3 (2026-12-01), heuristics named in FIRST-COHORT-PR.md.
# Redactions one report may hold (a person blacks out phrases, not
# thousands of single letters; a request beyond it is refused).
MAX_REDACTIONS = 1000
# The free section ("Anything else Peter should know?"), in characters.
MAX_FREE_CHARS = 10_000
# The heading the free section is sent under, after the redacted draft.
FREE_HEADING = "Anything else"
# What every redacted character becomes in the text the founder reads.
REDACTION_CHAR = "█"
# What a run of bars becomes in the text the introduction is drafted from
# (the report as sent: the model never reads what was blacked out).
REDACTED_FOR_MODEL = "[redacted]"

# ── Plain sentences the routes answer with ──────────────────────────────
NOT_FOUND = "Not found"
NO_INVITATION = "You have no invitation to a group."
NOT_OPEN = "This invitation is no longer open."
TAKEN = "This invitation was accepted from another account."
OTHER_INVITATION = "You have already accepted another invitation."
OWNER_CLAIM = "You started this group. The invitation is for someone else."
INTERVIEW_FIRST = "Start the interview first."
# Peter, 2026-12-01: sending the report is one-off. Once it is sent,
# nothing of it changes and it is not sent again.
REPORT_SENT = ("The report has been sent. It can't be changed or sent "
               "again.")
REPORT_SENT_SKIP = "The report has been sent."
REPORT_EMPTY = "The report is empty. To send nothing, choose Send nothing."
NO_REPORT = "There is no report yet."
MEMBERS_ONLY = "Only members of the group can do this."
NO_REPORT_FOR_INTRO = ("There is no report to draft an introduction from. "
                       "You can write your introduction yourself.")
INTRO_NOT_SHARED = "Share it with the group first."
NO_GROUP_CIRCLE = ("The group has no circle to share with: its founder's "
                   "account is gone.")
NOT_YOURS = "That entry is not yours."
AI_OFF = ("Your account is set to No AI, so Loore drafts nothing. You can "
          "write it yourself.")
AI_OFF_INTERVIEW = ("Your account is set to No AI, so Loore can't hold the "
                    "interview. You can still send a report you write "
                    "yourself, or send nothing.")
REPORT_AI_OFF = ("The report is set to No AI, so Loore can't draft from it. "
                 "You can write your introduction yourself.")
DECLINE_NOT_YOURS = ("Only the person who accepted this invitation can "
                     "decline it.")
DECLINE_NOT_FOR_YOU = ("This invitation is for someone else, so only they "
                       "can decline it.")
# Round 3.
NO_GROUP = "This invitation has no group to join."
AI_OFF_REFLECTION = ("Your account is set to No AI, so Loore can't hold "
                     "this conversation.")
REPORT_NOTHING_TO_SEND = ("There is nothing to send yet. Write something "
                          "under \"Anything else\", or ask Loore for a "
                          "draft.")
REDACTIONS_EXIST = ("Drafting again discards your redactions. Confirm it "
                    "to go on.")
REPORT_CHANGED = ("Your report changed in another window. Check it again, "
                  "then send.")
DRAFT_CHANGED = ("Your draft changed since you blacked parts of it out, so "
                 "those parts are no longer marked. Check it again, then "
                 "send.")
DRAFTING_NOW = "Loore is writing a new draft. Send it when it is ready."
REDACTION_INVALID = ("That part of the report is no longer there. Reload "
                     "the page.")
NO_DRAFT = "There is no draft to redact."


def cohort_circle_text(cohort):
    name = cohort.name if cohort is not None else "a group"
    return (f"Loore keeps this circle for {name}: its name and its "
            "people follow the group.")


def cohort_leave_text(cohort):
    return (f"You read this as a member of {cohort.name}. To stop seeing "
            "someone's entries, hide them. To leave the group, tell "
            f"{founder_name(cohort)}.")


class CohortError(Exception):
    """A refused cohort request, with the plain sentence it answers."""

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
    """Drop what this database session remembers about cohorts: after
    every flush, commit and rollback, as Circles does with its sets."""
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


def offers_group(cohort):
    """The cohort offers the group (the interview, the report, the call,
    the group page). A row from before the column (NULL) does."""
    return cohort is not None and cohort.offers_group is not False


def invitation_state(inv):
    """The one state the founder's line shows, from the timestamps:
    declined > closed > admitted > call_done > report_sent |
    report_skipped (the later of the two) > report_drafted >
    interview_started > reflection_started > claimed > opened >
    invited. The reflection runs beside the interview: an interview
    begun shows over it."""
    if inv.declined_at:
        return "declined"
    if inv.closed_at:
        return "closed"
    if inv.admitted_at:
        return "admitted"
    if inv.call_done_at:
        return "call_done"
    if inv.report_sent_at or inv.report_skipped_at:
        sent, skipped = inv.report_sent_at, inv.report_skipped_at
        if sent and (not skipped or sent >= skipped):
            return "report_sent"
        return "report_skipped"
    if inv.report_drafted_at:
        return "report_drafted"
    if inv.interview_started_at:
        return "interview_started"
    if inv.reflection_started_at:
        return "reflection_started"
    if inv.claimed_at or inv.user_id:
        return "claimed"
    if inv.first_opened_at:
        return "opened"
    return "invited"


def is_claimed(inv):
    """Accepted once, by an account that may no longer exist: an
    invitation is never accepted twice (its letter, admission and states
    were the first person's)."""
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


# ── The two drafts' statuses ────────────────────────────────────────────

def _stale(started_at, now=None):
    return (started_at is None
            or (now or datetime.utcnow()) - started_at > DRAFT_STALE_AFTER)


def task_status(inv, field):
    """The draft status *field* as the person should see it: a running
    status older than DRAFT_STALE_AFTER is "failed"."""
    status = getattr(inv, field)
    if status in RUNNING and _stale(getattr(inv, STARTED_AT[field])):
        return FAILED
    return status


def expire_stale_task(inv, field):
    """Write "failed" over a running status that is stale. Returns True
    when it changed (the caller commits)."""
    if getattr(inv, field) in RUNNING and task_status(inv, field) == FAILED:
        setattr(inv, field, FAILED)
        return True
    return False


def start_task(inv, field):
    """Mark the draft *field* pending, in one conditional update, unless
    one is running already: of two requests at once (a double click) one
    queues the draft. Returns the stamp the task is queued with (its
    started-at time), or None when another request was first. Commits."""
    from sqlalchemy import or_
    now = datetime.utcnow()
    status_col = getattr(CohortInvitation, field)
    started_col = getattr(CohortInvitation, STARTED_AT[field])
    claimed = CohortInvitation.query.filter(
        CohortInvitation.id == inv.id,
        or_(status_col.is_(None), status_col.notin_(RUNNING))).update(
        {status_col: PENDING, started_col: now}, synchronize_session=False)
    db.session.commit()
    db.session.refresh(inv)
    return now if claimed else None


def stamp_of(when):
    return when.isoformat() if when is not None else None


def report_step_done(inv, cohort=None):
    """Nothing more to do in the report step: sent, or (an earlier
    round's) "Send nothing", or a cohort that offers no group."""
    if cohort is None:
        cohort = db.session.get(Cohort, inv.cohort_id)
    if not offers_group(cohort):
        return True
    return bool(inv.report_sent_at or inv.report_skipped_at)


def founder_name(cohort):
    """The name the founder signs with, else the owner's username."""
    if cohort.founder_name:
        return cohort.founder_name
    owner = (db.session.get(User, cohort.owner_user_id)
             if cohort.owner_user_id else None)
    return owner.username if owner else "the founder"


def founder_username(cohort):
    owner = (db.session.get(User, cohort.owner_user_id)
             if cohort.owner_user_id else None)
    return owner.username if owner else None


# ── The access hooks ────────────────────────────────────────────────────

def cohort_circle_user_ids():
    """Ids of the accounts Circles is on for because of a cohort: every
    cohort's founder, and every account bound to a live invitation
    (privacy.circles_enabled_for). One query per database session."""
    cache = _cache()
    ids = cache.get("circle_ids")
    if ids is None:
        owners = {uid for (uid,) in db.session.query(
            Cohort.owner_user_id).filter(Cohort.owner_user_id.isnot(None))}
        bound = {uid for (uid,) in db.session.query(
            CohortInvitation.user_id).filter(
            CohortInvitation.user_id.isnot(None),
            CohortInvitation.declined_at.is_(None),
            CohortInvitation.closed_at.is_(None))}
        ids = cache["circle_ids"] = frozenset(owners | bound)
    return ids


def is_cohort_person(user_id):
    return cohort_enabled() and user_id in cohort_circle_user_ids()


def free_access(user):
    """*user* is bound to a live invitation whose cohort is free today
    (free_until is today or later, UTC): let in with full access, AI
    included, without a card, as if its plan were set by hand
    (User.plan_set_by_hand). False while COHORT_V1 is off, with no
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
    paid-features clauses of the background jobs). Empty while COHORT_V1
    is off, with no query."""
    if not cohort_enabled():
        return []
    today = datetime.utcnow().date()
    return sorted({uid for (uid,) in db.session.query(
        CohortInvitation.user_id).join(
        Cohort, Cohort.id == CohortInvitation.cohort_id).filter(
        CohortInvitation.user_id.isnot(None),
        CohortInvitation.declined_at.is_(None),
        CohortInvitation.closed_at.is_(None),
        Cohort.free_until.isnot(None),
        Cohort.free_until >= today)})


def free_until_of(user):
    """The free period's last day (a date) for *user*, or None (also for
    an account whose own subscription applies, free_access)."""
    if (getattr(user, "subscription_grants_access", False)
            or getattr(user, "alpha_free_month_active", False)):
        return None
    inv = invitation_for_user(user.id)
    if not is_live(inv):
        return None
    cohort = db.session.get(Cohort, inv.cohort_id)
    return cohort.free_until if cohort else None


def free_ceiling_start(user):
    """The free period's model-cost ceiling (Peter, 2026-11-30: the free
    period is the trial: the trial's ceiling, SUBSCRIPTION_TRIAL_SPEND_
    LIMIT_USD in all) counts the spend from the moment the person accepted
    the invitation (``claimed_at``). None when the account is not in a
    cohort's free period (free_access: also None while COHORT_V1 is off,
    and for an account whose own subscription applies), and for one whose
    plan was set by hand apart from the cohort."""
    if not free_access(user):
        return None
    # A plan set by hand apart from the cohort (alpha, pro, an alpha
    # tester's free month still to come) gives access by itself, with no
    # trial ceiling: the invitation does not add one (an invitation does
    # not make an account worse off; as for an own subscription, W5).
    # The cohort's own free period counts as set by hand through
    # free_access, which is not what is read here.
    if ((getattr(user, "plan", None) or "free") in User.VOICE_MODE_PLANS
            or getattr(user, "alpha_free_month_upcoming", False)):
        return None
    inv = invitation_for_user(user.id)
    if not is_live(inv):
        return None
    return inv.claimed_at


def free_cap_message(user):
    """The sentence for an account stopped by the free period's ceiling:
    it names the state and whom to write to, never a payment."""
    inv = invitation_for_user(user.id)
    cohort = db.session.get(Cohort, inv.cohort_id) if inv else None
    if cohort is None:
        return ("You've reached the usage limit of your free period. Write "
                "to the founder of your group about it.")
    return (f"You've reached the usage limit of your free period in "
            f"{cohort.name}. Write to {founder_name(cohort)} about it.")


# The routes an account reaches before it has claimed its invitation,
# whatever its subscription or approval (the subscription gate and the
# approval gate ask these while COHORT_V1 is on).
_OPEN_EXACT = {("POST", "/api/cohort/claim"), ("GET", "/api/cohort/me")}


def open_without_subscription(method, path):
    if not cohort_enabled():
        return False
    path = path.rstrip("/") or "/"
    return path.startswith("/api/invitation/") or (method, path) in _OPEN_EXACT


def open_without_approval(path):
    """The invitation page's routes are public: also for a signed-in
    account still waiting for approval."""
    return cohort_enabled() and path.startswith("/api/invitation/")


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


def member_ids(cohort):
    """The group: every admitted, live, bound account that is not being
    deleted, and the founder."""
    ids = {uid for (uid,) in db.session.query(CohortInvitation.user_id).join(
        User, User.id == CohortInvitation.user_id).filter(
        CohortInvitation.cohort_id == cohort.id,
        CohortInvitation.admitted_at.isnot(None),
        CohortInvitation.declined_at.is_(None),
        CohortInvitation.closed_at.is_(None),
        User.deleted_at.is_(None))}
    if cohort.owner_user_id:
        ids.add(cohort.owner_user_id)
    return ids


def is_member(cohort, user_id):
    return user_id is not None and user_id in member_ids(cohort)


def group_circle(cohort):
    """The one circle Loore keeps for *cohort*: its founder's, marked
    with the cohort (sync_cohort_circles). None before the first admit,
    and for a cohort whose founder's account is gone."""
    if cohort is None or not cohort.owner_user_id:
        return None
    return (Circle.query.filter_by(cohort_id=cohort.id,
                                   user_id=cohort.owner_user_id)
            .order_by(Circle.id.asc()).first())


def member_group_circle(circle_id, user_id):
    """The circle *circle_id* when it is a group's circle that *user_id*
    is in (a member, or the founder, who is in his own), else None. The
    only circle a person shares with without owning it
    (circles.usable_circle). None while COHORT_V1 is off."""
    if not cohort_enabled():
        return None
    try:
        circle_id = int(circle_id)
    except (TypeError, ValueError):
        return None
    return (Circle.query.join(CircleMember,
                              CircleMember.circle_id == Circle.id)
            .filter(Circle.id == circle_id, Circle.cohort_id.isnot(None),
                    CircleMember.user_id == user_id).first())


def member_group_circles(user_id):
    """The groups' circles *user_id* is in but does not own (they are
    listed with the person's own circles). Empty while COHORT_V1 is
    off."""
    if not cohort_enabled() or user_id is None:
        return []
    return (Circle.query.join(CircleMember,
                              CircleMember.circle_id == Circle.id)
            .filter(Circle.cohort_id.isnot(None),
                    CircleMember.user_id == user_id,
                    Circle.user_id != user_id)
            .order_by(Circle.created_at.asc(), Circle.id.asc()).all())


def new_code():
    return secrets.token_urlsafe(24)


def slugify(name):
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:48]
    base = base or "cohort"
    slug, n = base, 1
    while Cohort.query.filter_by(slug=slug).first() is not None:
        n += 1
        slug = f"{base}-{n}"
    return slug


def clean_handle(raw):
    return (raw or "").strip().lstrip("@").strip().lower()


# ── Preparing the invited person's account ──────────────────────────────

def prepare_invited_account(handle, x_lookup=False, payer_id=None):
    """Approve the X handle so that the person's X sign-in finds or
    creates an approved account: the admin whitelist's own function
    (routes/admin.whitelist_x_handle) makes the account with the handle's
    X id; an account that already holds that id is used as it is. Then
    the account is approved by hand when it is not (payments off, the
    whitelist leaves it unapproved for the pre-fill workflow). Returns
    (user, x_id). Raises CohortError with the whitelist's answer, or for
    an account the admin blocked. Commits."""
    from backend.routes.admin import WhitelistRefused, whitelist_x_handle
    from backend.utils.approval import (
        approved_by_hand, counts_as_approved, is_blocked)
    try:
        user, resolved = whitelist_x_handle(handle, x_lookup=x_lookup,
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
    if not counts_as_approved(user):
        user.approved = True
        user.approved_at = datetime.utcnow()
        approved_by_hand(user)
        from backend.utils.subscriptions import convert_if_alpha
        convert_if_alpha(user)
        db.session.commit()
    return user, user.twitter_id


def claim_refusal(inv, user):
    """Why *user* may not accept *inv*, as a CohortError, or None."""
    if not is_live(inv):
        return CohortError(NOT_OPEN, 409, code="cohort_not_open")
    if is_claimed(inv):
        if inv.user_id is not None and inv.user_id == user.id:
            return None
        return CohortError(TAKEN, 409, code="cohort_taken")
    cohort = db.session.get(Cohort, inv.cohort_id)
    if cohort is not None and cohort.owner_user_id == user.id:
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
# Peter, 2026-11-30: "anyone else can click the link for the Loore
# interview. What will happen to them? I suggest they should go to a
# waiting list (same as in Alpha, but it would say Beta). I, as the admin,
# will be notified about it with info whether they are in CA and whether
# we have a profile for them." An account that signs in with X from an
# invitation's page (either button) and is not the one invited waits for
# the founder through the Alpha's own waiting list: not approved, held
# from letting itself in (``approval_hold_at``, as the gate's daily hold
# does), until the admin's Activate. The founder gets the existing admin
# notice email and finds the account in Admin -> Cohorts.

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


def is_founder_of(inv, user):
    cohort = db.session.get(Cohort, inv.cohort_id) if inv else None
    return bool(cohort is not None and user is not None
                and cohort.owner_user_id == user.id)


def came_through(user, inv, now=None):
    """*user* came to *inv*'s page (a live invitation: not declined, not
    closed) and is not the person it is for: put
    them on the waiting list (not approved, held from letting itself in
    while payments are on, the gate's own hold), mark where they came
    from, and queue the founder's notice. Nothing for the invited
    account, the founder, an account already let in, a blocked or
    deleting one, or one marked before (one notice per account). Returns
    True when marked now. Commits."""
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
        from backend.tasks.cohort_report import notify_came_through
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
    user.approved = True
    user.approved_at = now or datetime.utcnow()
    approved_by_hand(user)
    convert_if_alpha(user)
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
        # An invitation of this group made for them since (an open one,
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


def waitlist_fields(user):
    """The current-user payload's ``cohort_waitlist`` (COHORT_V1 only): for
    an account waiting because it came through an invitation's link, the
    group and founder the waiting page names; else None."""
    from backend.utils.approval import counts_as_approved
    if not user.came_through_invitation_id or counts_as_approved(user):
        return None
    inv = db.session.get(CohortInvitation, user.came_through_invitation_id)
    cohort = db.session.get(Cohort, inv.cohort_id) if inv else None
    if cohort is None:
        return None
    return {"cohort": cohort.name, "founder": founder_name(cohort)}


# ── The interview ───────────────────────────────────────────────────────

def _plain(text):
    """Founder text put into a person's prompt never acts as a
    placeholder there: braces become parentheses."""
    return (text or "").replace("{", "(").replace("}", ")")


def personal_letter(inv):
    """The parts of the letter written for this person: the public one,
    then the private one (each only when there). Reads the letter: for
    the person's own prompts and their own page."""
    parts = [p for p in (inv.get_letter().strip(),
                         inv.get_letter_private().strip()) if p]
    return "\n\n".join(parts)


def _fill(section, values):
    """*section* with each placeholder of *values* filled, in one pass:
    text filled in for one placeholder is never searched for another."""
    pattern = re.compile("|".join(re.escape(k) for k in values))
    return pattern.sub(lambda m: values[m.group(0)], section)


def _base_prompt(user_id, mode):
    from backend.utils.prompts import get_user_prompt
    return get_user_prompt(
        user_id, "voice" if mode == "voice" else "textmode") or ""


def compose_interview_prompt(user_id, cohort, inv, mode):
    """The interview thread's prompt text: the person's own agentic
    prompt for *mode* (their Voice or Text prompt, edited or Loore's),
    then the interview section with the cohort's name, the part of the
    letter everyone reads, what the group is, the founder's name, the
    letter written for the person (public and private parts) and whether
    a profile was prepared for them filled in. Never the question stored
    for the private reflection (round 3: the interview must not ask it).
    Reads the letter."""
    from backend.utils.prompts import load_default_prompt
    section = load_default_prompt(INTERVIEW_KEY) or ""
    section = _fill(section, {
        "{founder_name}": _plain(founder_name(cohort)),
        # The name the web app's link back to /cohort carries (the NavBar).
        "{cohort_name}": _plain(cohort.name or ""),
        "{profile_note}": (PROFILE_NOTE_YES if has_profile(user_id)
                           else PROFILE_NOTE_NO),
        "{cohort_about}": _plain(cohort.about or ""),
        "{group_about}": _plain(cohort.group_about or GROUP_ABOUT_DEFAULT),
        "{invitation_letter}": _plain(personal_letter(inv)),
    })
    return _base_prompt(user_id, mode).rstrip() + "\n\n" + section


# The private reflection's first message (round 3; Peter, 2026-12-01).
# With a question stored on the invitation: privacy, where the question
# comes from, then the question word for word. Without one: Peter's
# default.
REFLECTION_WITH_QUESTION = (
    "Your first message is one or two short sentences and then the "
    "question, nothing else. The sentences say that this conversation is "
    "private (nobody else can read it, {founder_name} included), and that "
    "a question was prepared for them from their public tweets, one that "
    "they might benefit from asking themselves. Then ask the question "
    "below, word for word, without changing, shortening or explaining "
    "it:\n\n{first_question}")
REFLECTION_DEFAULT = (
    "Your first message is one or two short sentences and then one "
    "question, nothing else. The sentences say that this conversation is "
    "private (nobody else can read it, {founder_name} included). Then ask "
    "them to reflect on what brought them into this moment in time, and "
    "what their expectations from, or hopes for, Loore are.")
# What the group is, when the founder wrote nothing of his own.
GROUP_ABOUT_DEFAULT = ("A small group that meets on calls about how the "
                       "arrival of transformative AI lands on each of them, "
                       "and what they can do about it.")


# What the prompt layer acts on when it reads a prompt for a reply: a
# personal placeholder ({user_profile}, {user_export?days=7}, …), the
# Community Archive's ({ca_tweets…}) and a quote ({quote:…},
# {quote_ext:…}). Only these are neutralized in the stored question;
# every other brace stays as written, so the question is asked word for
# word ("What does {home} mean to you now?").
_PROMPT_TOKEN = re.compile(r"\{((?:user_|ca_tweets|quote)[^{}]*)\}")


def _inert(text):
    """*text* with every token the prompt layer would act on turned into
    plain text (its braces become parentheses); other braces kept."""
    return _PROMPT_TOKEN.sub(lambda m: f"({m.group(1)})", text or "")


def reflection_opening_instruction(cohort, inv):
    """The first-message instruction of the private reflection: with the
    stored question word for word (only a token the prompt layer would
    act on is made inert), or Peter's default. Reads the question."""
    question = inv.get_first_question().strip()
    if question:
        return _fill(REFLECTION_WITH_QUESTION, {
            "{founder_name}": _plain(founder_name(cohort)),
            "{first_question}": _inert(question),
        })
    return _fill(REFLECTION_DEFAULT,
                 {"{founder_name}": _plain(founder_name(cohort))})


def compose_reflection_prompt(user_id, cohort, inv, mode):
    """The private reflection's prompt text: the person's own agentic
    prompt for *mode*, then the reflection section with the founder's
    name, the letter written for the person and the first-message
    instruction (the stored question word for word, or the default)
    filled in. Reads the letter and the question."""
    from backend.utils.prompts import load_default_prompt
    section = load_default_prompt(REFLECTION_KEY) or ""
    section = _fill(section, {
        "{founder_name}": _plain(founder_name(cohort)),
        "{invitation_letter}": _plain(personal_letter(inv)),
        # Inert already: the question keeps its own braces.
        "{first_message}": reflection_opening_instruction(cohort, inv),
    })
    return _base_prompt(user_id, mode).rstrip() + "\n\n" + section


def interview_prompt_version(user_id, text, key=INTERVIEW_KEY):
    """A prompt version of the person's own holding *text*, for the
    interview's (or the reflection's, *key*) thread's prompt node to
    link (so the thread renders, caches and pins its documents like any
    agentic thread). Flushes."""
    from backend.utils.prompts import PROMPT_DEFAULTS, default_prompt_hash
    version = UserPrompt(
        user_id=user_id, prompt_key=key,
        title=PROMPT_DEFAULTS[key]["title"],
        generated_by="cohort",
        based_on_default_hash=default_prompt_hash(key))
    version.set_content(text)
    db.session.add(version)
    db.session.flush()
    return version


def own_node(node, user_id):
    return (node is not None and node.deleted_at is None
            and (node.human_owner_id or node.user_id) == user_id)


def interview_root(inv, user_id):
    """The invitation's interview thread root, when it is the person's
    own, alive, interview prompt node; else None."""
    if inv is None or not inv.interview_node_id:
        return None
    root = db.session.get(Node, inv.interview_node_id)
    if not own_node(root, user_id) or root.get_prompt_key() != INTERVIEW_KEY:
        return None
    return root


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
    interview thread: the tip is its newest alive node of the person's
    own (their messages and the AI replies they asked for), the path the
    nodes that lead to it. (None, []) for a thread with nothing below
    its root. Ids only."""
    from backend.utils.thread_tree import subtree_walk
    walk = subtree_walk([root_id], name="cohort_interview_walk")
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


def _is_ai(node):
    return node.node_type == "llm" or node.llm_model is not None


def interview_transcript(inv, user):
    """The text the report is drafted from: the person's interview
    thread as it ends (thread_path), their messages and the
    interviewer's, each labelled. Only nodes of their own, alive,
    finished, and whose ai_usage lets a model read them (No AI means no
    AI). Returns (text, nodes), ("", []) when there is nothing. Reads
    the interview: called only by the draft task, for the person."""
    from backend.utils.encryption import prefetch_deks
    from backend.utils.privacy import AI_ALLOWED
    root = interview_root(inv, user.id)
    if root is None:
        return "", []
    _tip, path = thread_path(root.id, user.id)
    if not path:
        return "", []
    by_id = {n.id: n for n in Node.query.filter(Node.id.in_(path))}
    nodes = []
    for nid in path:
        n = by_id.get(nid)
        if not own_node(n, user.id) or n.ai_usage not in AI_ALLOWED:
            continue
        if _is_ai(n) and n.llm_task_status not in (None, "completed"):
            continue
        nodes.append(n)
    prefetch_deks(n.content for n in nodes)
    parts, used = [], []
    for n in nodes:
        text = (n.get_content() or "").strip()
        if not text:
            continue
        parts.append(("Interviewer" if _is_ai(n) else "Me") + ":\n" + text)
        used.append(n)
    return "\n\n".join(parts), used


def draft_output_cap(model_id):
    """Output cap of a report or introduction draft call on *model_id*:
    room for a model's reasoning and the text, as the other background
    jobs give (llm_providers.DEFAULT_MAX_OUTPUT_TOKENS within the model's
    own cap; tasks/intentions.token_limits). A model that always thinks
    spends output tokens on reasoning first, and a low cap ended a draft
    mid-sentence (#366; the e2e test of 2026-11-27). The word limits stay
    in the prompts; the cap costs nothing unless it is used."""
    from flask import current_app
    from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS
    cfg = (current_app.config.get("SUPPORTED_MODELS") or {}).get(model_id) or {}
    return min(cfg.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
               DEFAULT_MAX_OUTPUT_TOKENS)


def nothing_reason(inv, user_id):
    """Why the report had nothing to draft: "no_ai" when the person's
    own messages in the interview are there but all set to No AI, else
    "empty" (they said nothing yet). Reads no text."""
    from backend.utils.privacy import AI_ALLOWED
    root = interview_root(inv, user_id)
    if root is None:
        return "empty"
    _tip, path = thread_path(root.id, user_id)
    mine = [n for n in Node.query.filter(Node.id.in_(path))
            if own_node(n, user_id) and not _is_ai(n)] if path else []
    if mine and all(n.ai_usage not in AI_ALLOWED for n in mine):
        return "no_ai"
    return "empty"


def has_own_words(nodes):
    """*nodes* (a transcript's) hold at least one message of the
    person's, not only the interviewer's."""
    return any(not _is_ai(n) for n in nodes)


# The interview prompt's {profile_note}: whether a profile is in the
# person's prompt, so the interviewer mentions one only when it exists.
PROFILE_NOTE_YES = ("A profile was prepared from their public tweets and is "
                    "included above; it may be wrong, and they can correct "
                    "it at any time.")
PROFILE_NOTE_NO = "No profile was prepared for this person."


def has_profile(user_id):
    """The person has a profile with text that a model may read (the
    one their prompt's {user_profile} brings in). Reads no content."""
    from backend.models import UserProfile
    from backend.utils.privacy import AI_ALLOWED
    latest = (UserProfile.query.filter_by(user_id=user_id)
              .order_by(UserProfile.created_at.desc(), UserProfile.id.desc())
              .with_entities(UserProfile.ai_usage,
                             func.length(UserProfile.content))
              .first())
    return bool(latest and latest[0] in AI_ALLOWED and (latest[1] or 0) > 0)


def report_prompt(cohort):
    from backend.utils.prompts import load_default_prompt
    return (load_default_prompt(REPORT_KEY) or "").replace(
        "{founder_name}", founder_name(cohort))


def intro_prompt():
    from backend.utils.prompts import load_default_prompt
    return load_default_prompt(INTRO_KEY) or ""


# ── The report by redaction (round 3) ───────────────────────────────────
#
# Peter, 2026-12-01: the person gets the report draft and can only select
# parts of it and black them out ("the black box character, that would
# replace each character that was selected"), and undo; then a free
# section; then send it, or delete the account. The draft stays the
# person's private node and is never shared. The redactions are ranges
# on it, kept here. What the founder reads is a new node of the person's,
# built on the server from the draft, the ranges and the free section:
# the text under a redaction never leaves the person's own draft.
#
# Offsets are in code points (Python's str indexes; the web app converts
# from the browser's UTF-16). A range never covers a line break or the
# markdown markers that open a line (a heading's #s, a list's bullet or
# number, a quote's >, the indentation): the characters are blacked out
# and the structure stays, so a redacted heading is still a heading.

_LINE_MARKERS = re.compile(
    r"[ \t]*(?:>[ \t]?)*[ \t]*"
    r"(?:#{1,6}(?=[ \t]|$)[ \t]*"
    r"|[-*+](?=[ \t])[ \t]+(?:\[[ xX]\][ \t]+)?"
    r"|\d{1,9}[.)](?=[ \t])[ \t]+)?")
# The same without a number: a line that opens with a number and a dot
# ("1985. The year…") is a list item only next to another one; alone, its
# number may be blacked out like any word.
_LINE_MARKERS_NO_NUMBER = re.compile(
    r"[ \t]*(?:>[ \t]?)*[ \t]*"
    r"(?:#{1,6}(?=[ \t]|$)[ \t]*"
    r"|[-*+](?=[ \t])[ \t]+(?:\[[ xX]\][ \t]+)?)?")
_NUMBERED_LINE = re.compile(r"[ \t]*(?:>[ \t]?)*[ \t]*\d{1,9}[.)][ \t]")


def _in_numbered_list(lines, i):
    """Line *i* opens with a number and a dot and the nearest line with
    text before or after it does too: an item of a numbered list."""
    if not _NUMBERED_LINE.match(lines[i]):
        return False
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(lines) and not lines[j].strip():
            j += step
        if 0 <= j < len(lines) and _NUMBERED_LINE.match(lines[j]):
            return True
    return False


def _redactable_spans(text):
    """[(start, end)] of each line's part that may be blacked out: after
    its opening markers (a heading's #s, a bullet, a quote's >, the
    number of an item of a numbered list), before its line break (and a
    CR before it)."""
    lines = text.split("\n")
    spans, start = [], 0
    for i, line in enumerate(lines):
        end = start + len(line)
        body_end = end - 1 if line.endswith("\r") else end
        markers = (_LINE_MARKERS if _in_numbered_list(lines, i)
                   else _LINE_MARKERS_NO_NUMBER)
        body_start = start + markers.match(line).end()
        if body_start < body_end:
            spans.append((body_start, body_end))
        start = end + 1
    return spans


def _merge(ranges):
    """Overlapping or touching ranges become one; sorted."""
    out = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [tuple(r) for r in out]


def _valid_pairs(ranges, length):
    """*ranges* as [(start, end)] ints within a text of *length*, or
    raises CohortError: a range that does not fit the draft (another
    version of it, or a made-up one) is refused, not clipped."""
    if not isinstance(ranges, list) or len(ranges) > MAX_REDACTIONS:
        raise CohortError(REDACTION_INVALID, 400,
                          code="cohort_redaction_invalid")
    pairs = []
    for r in ranges:
        if (not isinstance(r, (list, tuple)) or len(r) != 2
                or not all(isinstance(x, int) and not isinstance(x, bool)
                           for x in r)
                or not 0 <= r[0] < r[1] <= length):
            raise CohortError(REDACTION_INVALID, 400,
                              code="cohort_redaction_invalid")
        pairs.append((r[0], r[1]))
    return pairs


def normalize_redactions(text, ranges):
    """The redactions *ranges* on *text*, as stored: validated (refused
    when one does not fit), cut to the parts of each line that may be
    blacked out (never a line break or a line's opening markers), and
    merged where they overlap or touch. Raises CohortError."""
    pairs = _valid_pairs(ranges, len(text))
    spans = _redactable_spans(text)
    pieces = []
    for s, e in pairs:
        for a, b in spans:
            lo, hi = max(s, a), min(e, b)
            if lo < hi:
                pieces.append((lo, hi))
    merged = _merge(pieces)
    if len(merged) > MAX_REDACTIONS:
        raise CohortError(REDACTION_INVALID, 400,
                          code="cohort_redaction_invalid")
    return merged


def redacted_text(text, ranges):
    """*text* with every character of *ranges* replaced by REDACTION_CHAR
    (spaces too: one continuous bar), line breaks kept."""
    chars = list(text)
    for s, e in ranges:
        for i in range(max(0, s), min(e, len(chars))):
            if chars[i] not in "\r\n":
                chars[i] = REDACTION_CHAR
    return "".join(chars)


def draft_base(node):
    """Which version of the draft *node* redactions belong to: its id and
    how many times it was edited (every edit through the node route keeps
    a NodeVersion). No text is read."""
    from backend.models import NodeVersion
    edits = db.session.query(func.count(NodeVersion.id)).filter(
        NodeVersion.node_id == node.id).scalar() or 0
    return f"{node.id}:{edits}"


def stored_redactions(inv, draft):
    """The redactions kept for *draft* (the person's report node), or []
    when there are none or they were set on another draft or another
    version of it (a new draft, or an edit made elsewhere)."""
    if draft is None or not inv.report_redactions:
        return []
    if inv.report_redaction_base != draft_base(draft):
        return []
    import json
    try:
        return [tuple(r) for r in json.loads(inv.report_redactions)]
    except (TypeError, ValueError):
        return []


def bump_redaction_rev(inv):
    """The redaction counter moves one on, in the database (an UPDATE
    with the column's own value, so it only ever grows, whatever this
    request read); *inv*'s value is read again when next used."""
    db.session.flush()
    CohortInvitation.query.filter_by(id=inv.id).update(
        {CohortInvitation.report_redaction_rev:
         func.coalesce(CohortInvitation.report_redaction_rev, 0) + 1},
        synchronize_session=False)
    db.session.expire(inv, ["report_redaction_rev"])


def set_redactions(inv, ranges, base):
    """Keep *ranges* (normalized) for the draft version *base* (its
    draft_base, read from the locked row) and count the change. The
    caller commits."""
    import json
    inv.report_redactions = (json.dumps([list(r) for r in ranges],
                                        separators=(",", ":"))
                             if ranges else None)
    inv.report_redaction_base = base
    bump_redaction_rev(inv)


def clear_redactions(inv):
    """Redactions that no longer fit the draft go, and the counter moves
    (the caller commits)."""
    if inv.report_redactions or inv.report_redaction_base:
        inv.report_redactions = None
        inv.report_redaction_base = None
        bump_redaction_rev(inv)


def replace_draft(inv, node_id):
    """The invitation's draft becomes *node_id* (a new draft, or none):
    its redactions go, and the counter moves whatever was there, so a
    Send or a change made on the earlier draft is refused (the caller
    holds the row and commits)."""
    inv.report_node_id = node_id
    inv.report_redactions = None
    inv.report_redaction_base = None
    bump_redaction_rev(inv)


def redactions_for_send(inv, draft, base):
    """The redactions to apply to *draft* for anyone but its author,
    strictly, from rows the caller holds (the request's locked state:
    *draft* read under its row lock, *base* its draft_base computed from
    it); nothing here reads the database again. The ranges come back
    only when they verifiably belong to exactly this version of the
    draft, parse, fit it and are as stored when they were set. Anything
    else (another version, a stored value that does not parse or does
    not fit, ranges kept but none left, ranges without the version they
    belong to) raises CohortError: the text is never read unredacted for
    lack of them. [] only when none are kept and the version check
    passes."""
    import json
    refused = CohortError(DRAFT_CHANGED, 409, code="cohort_report_changed")
    stored_base = inv.report_redaction_base
    if stored_base is not None and stored_base != base:
        raise refused
    if not inv.report_redactions:
        return []
    if draft is None or stored_base is None:
        raise refused
    try:
        stored = json.loads(inv.report_redactions)
        ranges = normalize_redactions(draft.get_content() or "", stored)
    except (TypeError, ValueError, CohortError):
        raise refused
    if not ranges or [list(r) for r in ranges] != stored:
        raise refused
    return ranges


def lock_node(node_id):
    """The node *node_id* read again under its row lock (held until the
    caller commits), or None. PostgreSQL only, as lock_invitation."""
    if not node_id:
        return None
    return (Node.query.filter_by(id=node_id)
            .populate_existing().with_for_update().first())


def redaction_token(rev, draft_version, free_version):
    """The version token of a report's redaction state: the counter, and
    the draft's and the free section's draft_base ("-" for none)."""
    return f"{rev or 0}.{draft_version or '-'}.{free_version or '-'}"


def repair_report(inv, user_id):
    """The redaction page's state put right after a refusal or on load,
    under the invitation's row lock (taken here): a draft or free section
    the invitation names that is gone or no longer the person's is
    forgotten, and redactions that no longer fit the draft go; the
    counter moves for each. Returns True when redactions went (the page
    says so once). The caller commits."""
    inv = lock_invitation(inv)
    draft = (db.session.get(Node, inv.report_node_id)
             if inv.report_node_id else None)
    if inv.report_node_id and not own_node(draft, user_id):
        replace_draft(inv, None)
        draft = None
    free = (db.session.get(Node, inv.report_free_node_id)
            if inv.report_free_node_id else None)
    if inv.report_free_node_id and not own_node(free, user_id):
        inv.report_free_node_id = None
        bump_redaction_rev(inv)
    base = draft_base(draft) if draft is not None else None
    stale = (inv.report_redaction_base is not None
             and inv.report_redaction_base != base) or (
        bool(inv.report_redactions) and inv.report_redaction_base is None)
    if stale:
        had = bool(inv.report_redactions)
        clear_redactions(inv)
        return had
    return False


SENT_REPORT_FROZEN = "A sent report can't be changed."


def sent_report_edit_refusal(node, new_content):
    """The answer for an edit of *node*'s text when *node* is a report
    sent to a cohort's founder (round 3: sending is one-off and the
    report is redacted, never rewritten), else None. Its audience can
    still be narrowed (Only me) and it can be deleted; only its text is
    kept as sent. Nothing while COHORT_V1 is off."""
    if node is None or node.id is None or not cohort_enabled():
        return None
    if CohortInvitation.query.filter_by(
            report_sent_node_id=node.id).first() is None:
        return None
    if (new_content or "").strip() == (node.get_content() or "").strip():
        return None
    from flask import jsonify
    return jsonify({"error": SENT_REPORT_FROZEN,
                    "code": "cohort_report_sent"}), 409


def shared_with_founder(inv, node):
    """*node* is a shared entry the cohort's founder reads now."""
    from backend.utils.circles import is_shared_entry, reader_ids
    cohort = db.session.get(Cohort, inv.cohort_id)
    if node is None or cohort is None or not cohort.owner_user_id:
        return False
    return (is_shared_entry(node)
            and cohort.owner_user_id in reader_ids(node.id))


def sent_report(inv, user_id):
    """The report as the founder reads it: the node of the person's own
    that Send made (round 3), or, for a report sent in an earlier round,
    the draft itself while it is still shared with the founder."""
    def alive(node_id):
        node = db.session.get(Node, node_id) if node_id else None
        return node if own_node(node, user_id) else None
    node = alive(inv.report_sent_node_id)
    if node is not None:
        return node
    if inv.report_sent_node_id is None and inv.report_sent_at:
        draft = alive(inv.report_node_id)
        if draft is not None and shared_with_founder(inv, draft):
            return draft
    return None


def redactions_stale(inv, draft):
    """Redactions are kept but do not belong to *draft* as it is now (a
    new draft, or an edit made elsewhere). Whatever reads the draft for
    someone else must then stop, not read it unredacted."""
    return bool(inv.report_redactions) and (
        draft is None or inv.report_redaction_base != draft_base(draft))


def claim_redaction_rev(inv, seen_rev):
    """One conditional update: the redaction counter moves from
    *seen_rev* (the state the request checked) to the next, or nothing
    happens because another request moved it first. Of a redaction and a
    Send at the same moment, one goes on and the other is refused, so a
    report never goes out without a redaction just made. Returns True for
    the request that moved it; *inv* is then read again (the caller
    commits)."""
    seen = seen_rev or 0
    moved = CohortInvitation.query.filter(
        CohortInvitation.id == inv.id,
        func.coalesce(CohortInvitation.report_redaction_rev, 0) == seen,
    ).update({CohortInvitation.report_redaction_rev: seen + 1},
             synchronize_session=False)
    db.session.flush()
    db.session.refresh(inv)
    return bool(moved)


def lock_invitation(inv):
    """Hold *inv*'s row until the caller commits and read it again (the
    draft task, before it replaces the draft and its redactions).
    PostgreSQL only; SQLite has one writer at a time anyway."""
    return (CohortInvitation.query.filter_by(id=inv.id)
            .populate_existing().with_for_update().one())


def redaction_version(inv, draft, free):
    """An opaque token for the state the person sees: the count of
    redaction changes, and which draft and free-section nodes at which
    edit. A send or a change made on another state is refused. Ids and
    counts only."""
    return redaction_token(
        inv.report_redaction_rev,
        draft_base(draft) if draft is not None else None,
        draft_base(free) if free is not None else None)


_BARS = re.compile(f"{REDACTION_CHAR}+")


def intro_source_text(inv, sent):
    """What the introduction is drafted from: the report as it was sent
    (*sent*, the node Send made; never the draft, so nothing under a
    redaction can reach it, whatever happened to the draft since), only
    its first ``report_sent_body_chars`` characters (the redacted draft;
    the free section after it was for the founder), each run of bars
    replaced by REDACTED_FOR_MODEL. A report sent in an earlier round
    (no free section then) is read whole. The prompt leaves out the
    sections that were for the founder only. "" when nothing but bars
    and markers is left. Reads the sent report."""
    if sent is None:
        return ""
    text = sent.get_content() or ""
    if (inv is not None and inv.report_sent_node_id == sent.id
            and inv.report_sent_body_chars is not None):
        text = text[:inv.report_sent_body_chars]
    text = _BARS.sub(REDACTED_FOR_MODEL, text).strip()
    rest = re.sub(r"[#\s\-*>]", "", text.replace(REDACTED_FOR_MODEL, ""))
    return text if rest else ""


def report_text_to_send(draft_text, ranges, free_text):
    """What the founder reads: the draft with every redacted character
    replaced (line breaks kept), then the free section, word for word,
    under its heading when there is one."""
    return report_parts_to_send(draft_text, ranges, free_text)[0]


def report_parts_to_send(draft_text, ranges, free_text):
    """(the text the founder reads, how many of its characters are the
    redacted draft)."""
    body = redacted_text(draft_text or "", ranges).rstrip()
    if not body.strip():
        body = ""
    parts = [body] if body else []
    if (free_text or "").strip():
        parts.append(f"## {FREE_HEADING}\n\n{free_text}")
    return "\n\n".join(parts), len(body)


# ── The group's circle ──────────────────────────────────────────────────

def _circle_name(cohort, owner_id, circle_id=None):
    """The cohort's name for the group's circle, unless its owner (the
    founder) has a circle of his own by that name already."""
    from backend.utils.circles import MAX_CIRCLE_NAME_CHARS
    name = (cohort.name or "Group")[:MAX_CIRCLE_NAME_CHARS]
    clash = Circle.query.filter(Circle.user_id == owner_id,
                                func.lower(Circle.name) == name.lower())
    if circle_id is not None:
        clash = clash.filter(Circle.id != circle_id)
    if clash.first() is not None:
        name = (name[:MAX_CIRCLE_NAME_CHARS - 8] + " (group)")
    return name


def _lock_cohort(cohort):
    """Hold the cohort's row until the caller commits, so that two syncs
    (two admits at the same moment) run one after the other: the second
    sees the circle the first made. PostgreSQL only; SQLite has no row
    locks and runs one writer at a time anyway."""
    db.session.query(Cohort.id).filter(
        Cohort.id == cohort.id).with_for_update().first()


def sync_cohort_circles(cohort, now=None):
    """The group's one circle (Peter, 2026-11-30: "Couldn't the circle be
    mine, because I'll be adding/removing members, and anyone who is part
    of that circle can then use this circle?"): owned by the founder,
    marked with the cohort and named after it, whose people are exactly
    the admitted members and the founder himself (in his own circle, so
    that he reads what members share with it, with the usual note). Every
    person in it may share with it (circles.usable_circle); what is
    shared with it is read by everyone in it but its author. A person
    added also reads what was shared with it before
    (NEW_MEMBERS_READ_EARLIER_ENTRIES). Someone who left the group leaves
    the circle, and their entries that only the group read go back to
    Only me (_release_entries).

    Circles of the earlier design (one per member, holding the others)
    are converted once: the founder's becomes the group's circle, and
    each member's shares move into it with their times; a member's
    circle is then deleted.

    Members are added and removed through the Circles functions
    (circles.add_circle_member / remove_circle_member), so their side
    effects stay what an owner's own add or remove does. The caller
    commits."""
    from backend.utils import circles as cz
    now = now or datetime.utcnow()
    _lock_cohort(cohort)
    owner_id = cohort.owner_user_id
    members = member_ids(cohort)
    kept = (Circle.query.filter_by(cohort_id=cohort.id)
            .order_by(Circle.id.asc()).all())
    circle = next((c for c in kept if c.user_id == owner_id), None) \
        if owner_id else None
    if circle is None and owner_id and len(members) > 1:
        circle = Circle(user_id=owner_id, cohort_id=cohort.id,
                        name=_circle_name(cohort, owner_id), created_at=now)
        db.session.add(circle)
        db.session.flush()
    # The earlier design's circles: shares move into the group's circle
    # (or go back to their author when there is none), then they go.
    for old in kept:
        if circle is not None and old.id == circle.id:
            continue
        if circle is not None:
            _move_shares(old, circle)
        _release_entries(old, keep_authors=set())
        cz.delete_circle(old)
    db.session.flush()
    if circle is None:
        return
    want_name = _circle_name(cohort, owner_id, circle.id)
    if circle.name != want_name:
        circle.name = want_name
    users = {u.id: u for u in User.query.filter(User.id.in_(members))}
    have = {m.user_id: m for m in CircleMember.query.filter_by(
        circle_id=circle.id)}
    for gone in sorted(have.keys() - members):
        cz.remove_circle_member(have[gone])
    for new in sorted(members - have.keys()):
        cz.add_circle_member(circle, users[new],
                             NEW_MEMBERS_READ_EARLIER_ENTRIES, now=now)
    db.session.flush()
    _release_entries(circle, keep_authors=members)
    db.session.flush()


def _move_shares(old, circle):
    """Each share with *old* (a member's circle of the earlier design)
    becomes a share with the group's *circle*, keeping its time."""
    there = {nid for (nid,) in db.session.query(NodeCircle.node_id)
             .filter(NodeCircle.circle_id == circle.id)}
    for row in NodeCircle.query.filter_by(circle_id=old.id).all():
        if row.node_id not in there:
            db.session.add(NodeCircle(node_id=row.node_id,
                                      circle_id=circle.id,
                                      shared_at=row.shared_at))
            there.add(row.node_id)
    db.session.flush()


def _release_entries(circle, keep_authors):
    """Take out of *circle* every share of an author not in
    *keep_authors* (someone who left the group), and give each such entry
    back to its author as Only me when nobody else reads it then: its
    audience was the group (decided by the coordinator: what a closed
    member shared with the group is no longer read by it). An entry also
    shared with someone else keeps that audience. The same steps as the
    author's own take-back (an edit to Only me)."""
    from backend.models import NodeReader
    from backend.utils import circles as cz
    from backend.utils.privacy import PrivacyLevel
    owner = func.coalesce(Node.human_owner_id, Node.user_id)
    rows = (db.session.query(NodeCircle, owner)
            .join(Node, Node.id == NodeCircle.node_id)
            .filter(NodeCircle.circle_id == circle.id).all())
    leaving = [row for row, author in rows if author not in keep_authors]
    if not leaving:
        return
    node_ids = [row.node_id for row in leaving]
    for row in leaving:
        db.session.delete(row)
    db.session.flush()
    cz.forget_circle_access()
    for node in Node.query.filter(Node.id.in_(node_ids)).all():
        if not cz.is_shared_entry(node):
            continue
        if (NodeCircle.query.filter_by(node_id=node.id).first() is not None
                or NodeReader.query.filter_by(node_id=node.id).first()
                is not None):
            continue
        node.set_privacy_level(PrivacyLevel.PRIVATE.value)
        cz.leave_audience(node)


def close_for_deleted_account(user_id, now=None):
    """The account bound to these invitations is being deleted
    (account_deletion.delete_identity): each live one is closed, so it can
    never be accepted again, and a member leaves the group's circles.
    Returns how many were closed. The caller commits."""
    now = now or datetime.utcnow()
    closed, cohorts = 0, set()
    for inv in CohortInvitation.query.filter(
            CohortInvitation.user_id == user_id,
            CohortInvitation.declined_at.is_(None),
            CohortInvitation.closed_at.is_(None)):
        inv.closed_at = now
        closed += 1
        if inv.admitted_at:
            cohorts.add(inv.cohort_id)
    db.session.flush()
    for cohort_id in sorted(cohorts):
        cohort = db.session.get(Cohort, cohort_id)
        if cohort is not None:
            sync_cohort_circles(cohort, now=now)
    return closed


def group_of_share(node_id, reader_id):
    """The cohort through whose circle *reader_id* (someone in it) reads
    the entry *node_id*, or None. Reads no text; None while COHORT_V1 is
    off."""
    if not cohort_enabled():
        return None
    return (Cohort.query
            .join(Circle, Circle.cohort_id == Cohort.id)
            .join(NodeCircle, NodeCircle.circle_id == Circle.id)
            .join(CircleMember, CircleMember.circle_id == Circle.id)
            .filter(NodeCircle.node_id == node_id,
                    CircleMember.user_id == reader_id)
            .first())


def group_name_of_share(node_id, reader_id):
    """The name of group_of_share's cohort, or None (the Updates note)."""
    cohort = group_of_share(node_id, reader_id)
    return cohort.name if cohort is not None else None


def cohort_of_circle(circle):
    if circle is None or not circle.cohort_id or not cohort_enabled():
        return None
    return db.session.get(Cohort, circle.cohort_id)


def kept_circle_cohort(circle):
    """The cohort of a group's circle whatever COHORT_V1 says (the circle
    list marks it, and hand edits stay refused, after the experiment is
    switched off), or None for an ordinary circle."""
    if circle is None or not circle.cohort_id:
        return None
    return db.session.get(Cohort, circle.cohort_id)


# ── The group page ──────────────────────────────────────────────────────

def page_entries(cohort, viewer_id, limit=PAGE_ENTRIES):
    """The newest *limit* entries the group's members shared with its
    circle that *viewer_id* reads (the "Shared with you" set,
    privacy.readable_entry_ids), and the viewer's own entries shared with
    it, newest share first: [(node, shared_at)]. Reads no text."""
    from backend.utils.circles import is_shared_entry
    from backend.utils.privacy import readable_entry_ids
    circle = group_circle(cohort)
    if circle is None:
        return []
    members = member_ids(cohort)
    readable = set(readable_entry_ids(viewer_id))
    shared = dict(db.session.query(NodeCircle.node_id, NodeCircle.shared_at)
                  .filter(NodeCircle.circle_id == circle.id).all())
    if not shared:
        return []
    out = []
    for n in Node.query.filter(Node.id.in_(list(shared))):
        if n.deleted_at is not None or not is_shared_entry(n):
            continue
        owner = n.human_owner_id or n.user_id
        if owner not in members:
            continue
        if owner != viewer_id and n.id not in readable:
            continue
        out.append((n, shared[n.id]))
    out.sort(key=lambda t: (t[1], t[0].id), reverse=True)
    return out[:limit]


# ── The signed-in user's payload ────────────────────────────────────────

def user_fields(user):
    """The current-user payload's ``cohort`` and ``cohort_waitlist``
    (COHORT_V1 only; no keys while it is off). ``cohort``: for an account
    with a live invitation or a founder, what the NavBar link and the
    first-page redirect need. ``cohort_waitlist``: waitlist_fields."""
    if not cohort_enabled() or user is None:
        return {}
    return {**_cohort_role_fields(user),
            "cohort_waitlist": waitlist_fields(user)}


def profile_banner_fields(inv, user):
    """``profile_seen`` and ``profile_banner`` of the current user's
    ``cohort`` (round 3; Peter, 2026-12-01): an account that accepted an
    invitation and has a prepared profile is asked once, after its first
    reflection or interview, whether it has seen it; the question goes
    for good once the profile page is opened or it is dismissed.
    ``profile_seen`` is False while the profile page visit still counts
    (the page reports it); ``profile_banner`` says to show the banner
    now. Reads no content (the profile's length)."""
    if inv is None or not is_claimed(inv) or inv.user_id != user.id:
        return {"profile_seen": True, "profile_banner": False}
    if inv.profile_banner_done_at is not None or not profile_prepared(
            user.id):
        return {"profile_seen": True, "profile_banner": False}
    begun = bool(inv.reflection_started_at or inv.interview_started_at)
    return {"profile_seen": False, "profile_banner": begun}


def _cohort_role_fields(user):
    inv = invitation_for_user(user.id)
    if is_live(inv):
        cohort = db.session.get(Cohort, inv.cohort_id)
        return {"cohort": {
            "name": cohort.name if cohort else None,
            "slug": cohort.slug if cohort else None,
            "role": "member" if inv.admitted_at else "invited",
            "state": invitation_state(inv),
            "report_step_done": report_step_done(inv, cohort),
            "offers_group": offers_group(cohort),
            **profile_banner_fields(inv, user),
        }}
    owned = owned_cohorts(user.id)
    if owned:
        return {"cohort": {"name": owned[0].name, "slug": owned[0].slug,
                           "role": "founder", "state": None,
                           "report_step_done": True,
                           "offers_group": offers_group(owned[0]),
                           "profile_seen": True, "profile_banner": False}}
    return {"cohort": None}
