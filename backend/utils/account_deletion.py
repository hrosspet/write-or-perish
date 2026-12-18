"""Account deletion (#269): the identity layer on top of the data purge
(#268, backend/utils/user_purge.py).

Asking:
* The user asks on the Account page and types their username. An
  account with an email address confirms from a link mailed to it,
  inside a signed-in session of the account (as the email change of
  #260 does); an account without one is scheduled at once.
* An admin deletes from the dashboard: dry-run counts first, the
  username typed. It works the same as the user's own deletion (Peter,
  2026-10-13: "it should definitely work the same as user doing
  themselves"): the same grace period, and the user can restore it by
  signing in; until it starts, the admin can undo it
  (``undo_admin_deletion``).

Scheduling (``schedule_account_deletion``) hides the account at once
(``User.deleted_at``): every session stops working, sign-in links are
invalidated, the public pages answer 404, other members see its public
writing as deleted, and no background job runs for it. The deletion is
a ``UserDataPurge`` job with ``delete_account``, due after the grace
period. A waiting "Delete all my content" request of the user (theirs
or an admin's) becomes this job; what it was is kept in
``UserDataPurge.replaced``.

Signing in during the grace period offers a restore
(``restore_account``): the job is cancelled and the account shown again.
Once the job has started, nothing can be restored.

Deleting (``delete_identity``, called by ``user_purge.run_purge_job``
after the purge has verified that nothing of the user's is left):
* the user's tombstones (entries other people replied under, kept by the
  purge) move to the ``loore-erased`` account, like the cost rows;
* other rows' references to the account are cleared (``node.pinned_by``,
  ``poll.created_by``);
* the rows that exist only for the account are deleted
  (``username_history``, ``api_token``, ``clipper_connect_code``,
  ``changelog_read_state``);
* the account's handles, current and former, are reserved for
  USERNAME_RESERVE_DAYS (``ReleasedUsername``);
* every foreign key into ``user`` is counted and must be 0, then the
  user row is deleted. The job row (``user_data_purge``) stays, with ids
  and counts only.
A confirmation email goes to the address the account had, after the
commit.

Nothing here reads content: ids, names of tables and counts only.
"""
import logging
import time
from collections import Counter
from datetime import datetime, timedelta

from flask import jsonify, session
from itsdangerous import BadSignature, SignatureExpired
from sqlalchemy import func, null, or_

from backend.extensions import db
from backend.models import (
    ApiToken, ChangelogReadState, CheckoutSession, ClipperConnectCode,
    DiscountCode, DiscountCodeAttempt,
    DiscountRedemption, Invite, Node, Poll, Referral, ReleasedUsername, User,
    UserDataPurge, UsernameHistory,
)
from backend.utils import user_purge
from backend.utils.user_purge import (
    PURGE_GRACE_DAYS, PurgeIncomplete, active_job, plan_nodes, purge_refusal,
)

logger = logging.getLogger(__name__)

# ── Heuristics (see the PR for why each value) ──────────────────────────
# Peter's deletion rule (LOORE-ESSENCE "Deletion", 2026-10-02): a deleted
# account has a 30-day grace period. The same constant as the data purge.
ACCOUNT_DELETION_GRACE_DAYS = PURGE_GRACE_DAYS
# How long a deleted account's handles stay out of reach of new accounts.
USERNAME_RESERVE_DAYS = 365
# Lifetime of the emailed confirmation link.
DELETION_LINK_SECONDS = 3600
# How long a sign-in into a deleted account may take to answer the
# restore question (the offer lives in the browser's session).
RESTORE_OFFER_SECONDS = 15 * 60

_LINK_SALT = "account-deletion"
RESTORE_SESSION_KEY = "account_restore"


class AccountDeletionRefused(Exception):
    """The account cannot be deleted (now). ``code`` is for the client."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _now():
    return datetime.utcnow()


def format_day(value):
    """November 5, 2026 (UTC), for emails: month first, as every date in
    words (Peter, 2026-12-14)."""
    return f"{value.strftime('%B')} {value.day}, {value.year}" if value else ""


def session_user(user_id):
    """flask-login's user loader: the account behind a session or a
    remember cookie, or None. *user_id* is "<id>.<token>", or the bare id
    of a sign-in from before A.153 (utils/session_tokens: refused once
    the account's token changed; a bare id is upgraded). A deleted
    account in its grace period is signed out everywhere at once this
    way; signing in again offers a restore (routes/auth.py)."""
    from backend.utils import session_tokens
    user = session_tokens.user_for(user_id)
    if user is None or user.deleted_at is not None:
        return None
    session_tokens.keep_cookies_current(user_id, user)
    return user


# The 401 of a sign-in whose account was deleted (#777).
DELETED_ACCOUNT_CODE = "account_deleted"


def refused_sign_in():
    """When this request's sign-in stopped working because its account
    was deleted: the fields the 401 adds, else None.

    A deleted account loads as nobody (``session_user``), so its sessions
    get the 401 of a request without a sign-in. The iPhone keeps audio it
    has not sent yet under the account it was recorded under, and this
    tells it until when (#777): ``delete_on`` while the deletion waits
    and a sign-in can still restore the account; ``restorable`` false
    once the deletion has started, or the account is gone.

    Read after flask-login has tried the session and the remember cookie:
    either leaves the value it carried in ``session["_user_id"]``. Both
    cookies are signed by this server and already carry that id, so the
    answer adds only whether and when the account is deleted. Only for a
    sign-in that would still be the account's (its token current; a bare
    id while those are accepted, utils/session_tokens): one ended by Sign
    out everywhere gets the plain 401. Ids and a date only.
    """
    from backend.utils import session_tokens
    value = session.get("_user_id")
    parsed = session_tokens.parse(value)
    if parsed is None:
        return None
    user_id = parsed[0]
    user = db.session.get(User, user_id)
    if user is not None and user.deleted_at is None:
        return None
    if user is not None and session_tokens.user_for(value) is None:
        return None
    from backend.utils.timefmt import iso_utc
    job = deletion_job(user_id) if user is not None else None
    return {
        "code": DELETED_ACCOUNT_CODE,
        "user_id": user_id,
        "delete_on": iso_utc(job.scheduled_for) if job else None,
        "restorable": user is not None and not _deletion_started(user_id),
    }


def unauthorized_answer():
    """flask-login's 401 for an /api request without a working sign-in
    (backend/__init__.py), with ``refused_sign_in`` when it applies."""
    return jsonify({"error": "Unauthorized", **(refused_sign_in() or {})}), 401


# ── Who may be deleted ──────────────────────────────────────────────────

def _other_live_admin(user_id):
    return db.session.query(User.id).filter(
        User.is_admin.is_(True), User.id != user_id,
        User.deleted_at.is_(None)).first() is not None


def deletion_refusal(user):
    """(code, message) when *user* must not be deleted, else None: AI and
    system accounts never (deleting an AI account would delete every AI
    reply in Loore), and never the last admin who is not being deleted."""
    reason = purge_refusal(user)
    if reason == "no such account":
        return "not_found", "No such account."
    if reason:
        return "refused", (f"Refused ({reason}): AI and system accounts "
                           "are never deleted.")
    if user.is_admin and not _other_live_admin(user.id):
        return "last_admin", ("This is the last admin account. Make "
                              "another account an admin first.")
    return None


def account_deletion_info(user):
    """What the Account page states about deleting the account."""
    refusal = deletion_refusal(user)
    return {
        "grace_days": ACCOUNT_DELETION_GRACE_DAYS,
        "username_reserve_days": USERNAME_RESERVE_DAYS,
        # An account with an email address confirms from a mailed link.
        "confirm_by_email": bool(user.email),
        "link_expires_in": DELETION_LINK_SECONDS,
        "refusal": ({"code": refusal[0], "message": refusal[1]}
                    if refusal else None),
        # The account signs in with X, and whether this session holds that
        # sign-in's token, which the deletion revokes at X (Peter,
        # 2026-10-09). The dialog's X note depends on both.
        "x_sign_in": bool(user.twitter_id),
        "x_sign_in_revocable": session_x_sign_in_token(user) is not None,
    }


# ── "Sign in with X" (Peter, 2026-10-09: "pls ship the PRs with revoke") ─

def session_x_sign_in_token(user):
    """The OAuth 1.0a token of this request's "Sign in with X", when it is
    the X account *user* signs in with and has not expired; else None.

    flask-dance keeps the token in the browser's session after the
    sign-in; the server stores none. A session can hold another X
    account's token (a shared browser that signed in with X, then by
    email link), so the token's X user id must be the account's."""
    from flask import current_app, has_request_context
    if not has_request_context() or not user.twitter_id:
        return None
    bp = current_app.blueprints.get("twitter")
    try:
        token = bp.token if bp is not None else None
    except Exception:  # noqa: BLE001 - an unreadable token is no token
        return None
    if not isinstance(token, dict):
        return None
    if str(token.get("user_id") or "") != str(user.twitter_id):
        return None
    if not token.get("oauth_token") or not token.get("oauth_token_secret"):
        return None
    expires_at = token.get("expires_at")   # a UTC Unix time (flask-dance)
    if expires_at and float(expires_at) <= time.time():
        return None
    return token


def revoke_x_sign_in(user_id, token, during):
    """Invalidate a "Sign in with X" token (from session_x_sign_in_token)
    at X; *during* names the action in the log ("account deletion",
    "Disconnect X").

    Best effort, as the purge's revoke of the bookmark connection: one
    call bounded by X_REVOKE_TIMEOUT_SECONDS; a failure is logged without
    the token and never raises, so it never stops the action. X answering
    401 means the token was already invalid (the user removed Loore on
    X), a warning. Returns True when X confirmed; False without a token
    (no call) or when the call failed."""
    from flask import current_app
    from backend.utils.external_content import x_invalidate_sign_in_token
    from backend.utils.user_purge import X_REVOKE_TIMEOUT_SECONDS
    if token is None:
        return False
    try:
        x_invalidate_sign_in_token(
            token["oauth_token"], token["oauth_token_secret"],
            current_app.config.get("TWITTER_API_KEY"),
            current_app.config.get("TWITTER_API_SECRET"),
            timeout=X_REVOKE_TIMEOUT_SECONDS)
    except Exception as e:  # noqa: BLE001 - never stops the action
        status = getattr(getattr(e, "response", None), "status_code", None)
        (logger.warning if status == 401 else logger.error)(
            "%s of user %s: X did not revoke the X sign-in (%s%s); it goes "
            "ahead anyway", during, user_id, type(e).__name__,
            f", HTTP {status}" if status else "")
        return False
    logger.info("%s of user %s: the X sign-in was revoked at X", during,
                user_id)
    return True


def end_x_sign_in(user):
    """At the user's own deletion request: invalidate this session's
    "Sign in with X" token at X (revoke_x_sign_in), then drop it from the
    session. A failure never stops the deletion. A restore stays
    possible: signing in with X again asks X again. Returns True when X
    confirmed."""
    from flask import current_app
    ok = revoke_x_sign_in(user.id, session_x_sign_in_token(user),
                          "account deletion")
    # As routes/auth.py's _drop_x_token: the next "Sign in with X" in this
    # browser goes through X again (it would fail on the revoked token).
    bp = current_app.blueprints.get("twitter")
    if bp is not None:
        try:
            del bp.token
        except KeyError:
            pass
    return ok


# ── The emailed confirmation link (email accounts) ──────────────────────

def _serializer():
    from backend.utils.magic_link import _get_serializer
    return _get_serializer()


def issue_confirmation_link(user):
    """A token for the confirmation link; its hash and expiry go on the
    user row (a new request replaces the old link). Returns the token."""
    from backend.utils.magic_link import hash_token
    token = _serializer().dumps({"user_id": user.id}, salt=_LINK_SALT)
    user.account_deletion_token_hash = hash_token(token)
    user.account_deletion_expires_at = _now() + timedelta(
        seconds=DELETION_LINK_SECONDS)
    db.session.commit()
    return token


def check_confirmation(user, token):
    """None when *token* confirms *user*'s deletion now, else a reason:
    "invalid_or_expired" or "other_account" (the link belongs to another
    account than the signed-in one)."""
    from backend.utils.magic_link import hash_token
    if not isinstance(token, str) or not token:
        return "invalid_or_expired"
    try:
        payload = _serializer().loads(token, salt=_LINK_SALT,
                                      max_age=DELETION_LINK_SECONDS)
    except (SignatureExpired, BadSignature):
        return "invalid_or_expired"
    if not isinstance(payload, dict) or payload.get("user_id") != user.id:
        return "other_account"
    if (user.account_deletion_token_hash != hash_token(token)
            or user.account_deletion_expires_at is None
            or user.account_deletion_expires_at < _now()):
        return "invalid_or_expired"
    return None


# ── Schedule, restore ───────────────────────────────────────────────────

def _drop_public_pages(user):
    user_purge._drop_public_pages(user)


def _hide(user, now):
    """Hide the account and invalidate everything that signs in to it."""
    user.deleted_at = user.deleted_at or now
    user.magic_link_token_hash = None
    user.magic_link_expires_at = None
    from backend.utils.sign_in_links import withdraw_links
    withdraw_links(user.email)
    user.pending_email = None
    user.email_change_token_hash = None
    user.email_change_expires_at = None
    user.account_deletion_token_hash = None
    user.account_deletion_expires_at = None


def _own_legacy_ai_replies(user_id):
    """Set ``human_owner_id`` on the user's legacy AI replies (stored
    before the column existed, still NULL), so every check of a hidden
    owner covers them during the grace period. Which replies is the
    purge's own rule (``user_purge._legacy_ai_reply_ids``, the rule of
    ``find_human_owner`` and of the ``backfill-human-owner`` command):
    the nearest ancestor that is not an AI reply is the user's. A reply
    whose chain ends without such an ancestor gets no owner. Only rows
    still NULL change, ``updated_at`` is kept, and the value is the
    user's whether the deletion goes ahead or the account is restored.
    Returns how many rows changed."""
    changed = 0
    for chunk in user_purge._chunks(sorted(
            user_purge._legacy_ai_reply_ids(user_id))):
        changed += Node.query.filter(
            Node.id.in_(chunk), Node.node_type == "llm",
            Node.human_owner_id.is_(None),
        ).update({Node.human_owner_id: user_id,
                  Node.updated_at: Node.updated_at},
                 synchronize_session=False)
    return changed


def schedule_account_deletion(user, *, requested_by_id, source, at=None):
    """Hide the account and schedule its deletion, due at *at* (default:
    after the grace period, for the user's own request and an admin's
    alike). A waiting "Delete all my content" of the user (theirs or an
    admin's) becomes this job, and what it was is kept in ``replaced``.
    Returns the job. Raises AccountDeletionRefused, also when the account
    deletion is already waiting (an admin's request does not move the
    user's date, nor the other way round)."""
    now = _now()
    due = at or now + timedelta(days=ACCOUNT_DELETION_GRACE_DAYS)
    # One active job per user: the user row lock serialises requests. For
    # an admin, every admin row is locked (in id order, so two requests
    # cannot deadlock): the last-admin check reads the other admins, and
    # two admins deleting at the same moment must not both pass it.
    if user.is_admin:
        db.session.query(User.id).filter(User.is_admin.is_(True)).order_by(
            User.id).with_for_update().all()
    else:
        db.session.query(User).filter(
            User.id == user.id).with_for_update().one()
    job = active_job(user.id)
    # Checked under the locks.
    refusal = deletion_refusal(user)
    if refusal:
        db.session.rollback()
        raise AccountDeletionRefused(*refusal)
    if job is not None and job.status == "running":
        db.session.commit()
        raise AccountDeletionRefused(
            "already_running", "A deletion of this account's data is "
            "running now. Try again when it has finished.")
    if job is not None and job.delete_account:
        db.session.commit()
        raise AccountDeletionRefused(
            "already_scheduled", "This account is already deleted. It is "
            f"deleted forever on {format_day(job.scheduled_for)}.")
    if job is None:
        job = UserDataPurge(user_id=user.id, status="scheduled")
        db.session.add(job)
    else:
        # The waiting "Delete all my content" this job replaces, so an
        # admin's Undo of the account deletion can put it back as it was.
        job.replaced = {
            "source": job.source,
            "requested_by_id": job.requested_by_id,
            "scope": job.scope,
            "requested_at": job.requested_at.isoformat(),
            "scheduled_for": job.scheduled_for.isoformat(),
        }
    job.delete_account = True
    # Everything of the account's goes, also what a waiting "Delete all
    # my writing" did not hide (what the user wrote after it). The
    # writing that request hid stays hidden with the account.
    job.scope = "all"
    job.source = source
    job.requested_by_id = requested_by_id
    job.requested_at = now
    job.scheduled_for = due
    _own_legacy_ai_replies(user.id)
    _hide(user, now)
    db.session.commit()
    _drop_public_pages(user)
    # A running subscription (#438) does not renew during the grace
    # period: it ends with the period already paid. Best effort; the
    # purge cancels whatever still runs.
    from backend.utils.stripe_billing import stop_renewal_for_deletion
    stop_renewal_for_deletion(user)
    logger.warning("Account deletion of user %s scheduled for %s (job %s, "
                   "%s by %s)", user.id, due, job.id, source, requested_by_id)
    return job


def restore_account(user):
    """Cancel the waiting deletion, the user's own or an admin's, and show
    the account again. True when the account is live afterwards; False
    once the deletion has started (it can no longer be undone). The
    cancel is a conditional update on the job's status, so a restore and
    the beat's claim have one winner. If the deletion replaced a "Delete
    all my content", the writing that request hid is shown again too
    (restoring cancels both).

    The sign-ins the account had before its deletion stay ended: its
    session token is replaced (utils/session_tokens), so only the browser
    that restores it, which signs in afterwards, is signed in. An admin's
    Undo (``undo_admin_deletion``) puts the account back as it was,
    sign-ins included."""
    if user.deleted_at is None:
        return True
    # A "Delete all my content" this deletion replaced is cancelled with
    # it, and the writing it hid comes back, in the same transaction.
    cancelled = user_purge.cancel_jobs(
        UserDataPurge.user_id == user.id,
        UserDataPurge.delete_account.is_(True),
        cancelled_by_id=user.id)
    if not cancelled and _deletion_started(user.id):
        db.session.rollback()
        return False
    user.deleted_at = None
    from backend.utils.session_tokens import rotate
    rotate(user, commit=False)
    # An "alpha" account that was waiting to be deleted when the alpha free
    # month was given gets the same month now (#438).
    from backend.utils.subscriptions import convert_if_alpha
    convert_if_alpha(user)
    db.session.commit()
    user_purge.settle_restore(cancelled)
    _drop_public_pages(user)
    logger.warning("Account of user %s restored", user.id)
    return True


def undo_admin_deletion(job_id, admin_id):
    """The admin's Undo of an admin's waiting account deletion: the
    account is shown again, as the user's restore after signing in does.

    If the deletion replaced a waiting "Delete all my content"
    (``replaced``), that request is put back (its source, requester,
    scope and request date): the writing it hid stays hidden, and if the
    request was the user's own, only the user can restore it. Its due
    date is the later of its own and the account deletion's, never
    earlier than what the user was last told: otherwise an Undo after the
    old date would let the next beat delete for good writing that was
    shown as restorable until the account deletion's date.
    Otherwise the job is cancelled. Either way a conditional update on
    the job's status, so an Undo and the beat's claim have one winner.
    Returns True when the account is live afterwards; False when the job
    is not an admin's waiting account deletion any more (it started, or
    the user restored it)."""
    job = db.session.get(UserDataPurge, job_id)
    if job is None:
        return False
    user = db.session.get(User, job.user_id)
    if user is None:
        return False
    waiting = (UserDataPurge.id == job_id,
               UserDataPurge.status == "scheduled",
               UserDataPurge.delete_account.is_(True),
               UserDataPurge.source == "admin")
    replaced = job.replaced
    if replaced:
        n = UserDataPurge.query.filter(*waiting).update({
            UserDataPurge.delete_account: False,
            UserDataPurge.scope: replaced["scope"],
            UserDataPurge.source: replaced["source"],
            UserDataPurge.requested_by_id: replaced["requested_by_id"],
            UserDataPurge.requested_at: datetime.fromisoformat(
                replaced["requested_at"]),
            UserDataPurge.scheduled_for: max(
                datetime.fromisoformat(replaced["scheduled_for"]),
                job.scheduled_for),
            UserDataPurge.replaced: null(),
        }, synchronize_session=False)
    else:
        cancelled = user_purge.cancel_jobs(*waiting, cancelled_by_id=admin_id)
        n = len(cancelled)
    if not n:
        db.session.rollback()
        return False
    user.deleted_at = None
    # An "alpha" account that was waiting to be deleted when the alpha free
    # month was given gets the same month now (#438).
    from backend.utils.subscriptions import convert_if_alpha
    convert_if_alpha(user)
    db.session.commit()
    if not replaced:
        user_purge.settle_restore(cancelled)
    _drop_public_pages(user)
    logger.warning("Admin %s undid the deletion of account %s (job %s%s)",
                   admin_id, user.id, job_id,
                   "; its writing deletion waits again" if replaced else "")
    return True


def _deletion_started(user_id):
    """The account deletion can no longer be undone: it has started."""
    return db.session.query(UserDataPurge.id).filter(
        UserDataPurge.user_id == user_id,
        UserDataPurge.delete_account.is_(True),
        UserDataPurge.status.in_(("running", "failed", "done")),
    ).first() is not None


def deletion_job(user_id):
    """The account deletion waiting or running for *user_id*, or None."""
    return UserDataPurge.query.filter(
        UserDataPurge.user_id == user_id,
        UserDataPurge.delete_account.is_(True),
        UserDataPurge.status.in_(UserDataPurge.ACTIVE_STATUSES),
    ).order_by(UserDataPurge.id.desc()).first()


def restore_offer(user):
    """What the restore page shows for a deleted account in its grace
    period: the username and id, when it is deleted, and whether it can
    still be restored."""
    from backend.models import UserDataPurgeHidden
    from backend.utils.timefmt import iso_utc
    job = deletion_job(user.id)
    return {
        "username": user.username,
        # The iPhone keeps unsent audio under the account id (#777).
        "user_id": user.id,
        "delete_on": iso_utc(job.scheduled_for) if job else None,
        "restorable": not _deletion_started(user.id),
        # The deletion replaced a "Delete all my content" whose writing is
        # still hidden: a restore brings that writing back too (#268).
        "writing_comes_back": job is not None and db.session.query(
            UserDataPurgeHidden.id).filter(
            UserDataPurgeHidden.job_id == job.id).first() is not None,
    }


# ── The dry run (admin) ─────────────────────────────────────────────────

def count_account_data(user_id):
    """What deleting the account would delete, change and keep: the
    purge's counts, the identity layer's, and the blast radius (public
    writing, replies in other people's threads). Changes nothing. Raises
    PurgeRefused for an AI or system account."""
    counts = user_purge.purge_user_content(user_id, dry_run=True)
    plan = plan_nodes(user_id)
    owned = plan.owned_select(user_id)
    identity = {
        "user": 1,
        "username_history": UsernameHistory.query.filter_by(
            user_id=user_id).count(),
        "api_token": ApiToken.query.filter_by(user_id=user_id).count(),
        "changelog_read_state": ChangelogReadState.query.filter_by(
            user_id=user_id).count(),
        "node.pinned_by": Node.query.filter(
            Node.pinned_by == user_id, ~Node.id.in_(owned)).count(),
        "poll.created_by": Poll.query.filter(
            Poll.created_by == user_id).count(),
        # Kept as empty placeholders, moved to loore-erased.
        "node_reattributed": len(plan.keep),
    }
    blast = {
        "public_nodes": Node.query.filter(
            Node.id.in_(owned), Node.privacy_level == "public",
            Node.deleted_at.is_(None)).count(),
        "replies_to_others": sum(
            1 for pid in plan.parents.values()
            if pid is not None and pid not in plan.parents),
    }
    return {"counts": counts, "identity": identity, "blast_radius": blast}


# ── The deletion itself ─────────────────────────────────────────────────

def references_to_user(user_id):
    """Rows in any table whose foreign key points at the user row,
    {"table.column": count}. Read from the schema, so a table added later
    with a user foreign key is counted without a change here."""
    user_table = User.__table__
    out = {}
    for table in db.metadata.sorted_tables:
        if table is user_table:
            continue
        for fk in table.foreign_keys:
            if fk.column.table is not user_table:
                continue
            col = fk.parent
            n = db.session.query(func.count()).select_from(table).filter(
                col == user_id).scalar() or 0
            if n:
                out[f"{table.name}.{col.name}"] = n
    return out


def _reserve_usernames(handles, now):
    until = now + timedelta(days=USERNAME_RESERVE_DAYS)
    for handle in sorted(h for h in handles if h):
        row = ReleasedUsername.query.filter_by(username=handle).first()
        if row is None:
            db.session.add(ReleasedUsername(
                username=handle, released_at=now, reserved_until=until))
        else:
            row.released_at = now
            row.reserved_until = max(row.reserved_until, until)


def delete_identity(user_id, *, notify=True, reserve_handles=True):
    """Delete the account after its data has been purged. Flushes but
    does not commit: the caller commits it together with the job's
    "done", then calls the returned function for what happens outside
    the database (cache, email). Returns (counts, after_commit). Raises
    PurgeRefused, or PurgeIncomplete when anything of the user's is left
    that the purge should have deleted.

    A pre-filled account nobody claimed (#685) passes both False: nobody
    ever had the account, so no email goes to an address the admin added,
    and its handle is not held back from the person it belongs to, who
    may sign up later (the account never had a public page to protect)."""
    from backend.utils.system_accounts import get_erased_system_user

    user = db.session.get(User, user_id)
    refusal = deletion_refusal(user)
    if refusal:
        raise user_purge.PurgeRefused(refusal[1])
    U = user_id
    live = db.session.query(func.count(Node.id)).filter(
        or_(Node.user_id == U, Node.human_owner_id == U),
        Node.deleted_at.is_(None)).scalar()
    if live:
        raise PurgeIncomplete(f"live nodes still left: node={live}")

    erased = get_erased_system_user()
    now = _now()
    counts = Counter()
    # The purge's tombstones (other people's replies hang below them).
    # Only the owner columns change, updated_at is kept.
    for col, key in ((Node.user_id, "node.user_id"),
                     (Node.human_owner_id, "node.human_owner_id")):
        counts[key] += Node.query.filter(col == U).update(
            {col: erased.id, Node.updated_at: Node.updated_at},
            synchronize_session=False)
    counts["node.pinned_by"] += Node.query.filter(Node.pinned_by == U).update(
        {Node.pinned_by: None, Node.updated_at: Node.updated_at},
        synchronize_session=False)
    counts["poll.created_by"] += Poll.query.filter(Poll.created_by == U).update(
        {Poll.created_by: None}, synchronize_session=False)
    # Payments (#438). A subscription that still runs is cancelled at
    # Stripe first; while Stripe can't be reached the deletion waits and
    # is tried again. Stripe keeps its own records of the purchase (it is
    # the merchant of record). A code's uses stay counted without the
    # account; the codes the account tried and its checkouts go.
    from backend.utils.stripe_billing import (
        BillingNotConfigured, cancel_for_purge, delete_customer_for_purge)
    try:
        if cancel_for_purge(user):
            counts["stripe_subscription_cancelled"] += 1
        # The Stripe customer goes too: the name, email and address
        # Checkout asked for do not outlive the account.
        if delete_customer_for_purge(user):
            counts["stripe_customer_deleted"] += 1
    except BillingNotConfigured:
        # No Stripe key on this server (payments taken down): waiting
        # would never end. The deletion goes on; the job's counts and the
        # log say what is left at Stripe, for an admin to remove there.
        counts["stripe_not_removed_no_key"] += 1
        logger.error("Account of user %s deleted with its Stripe customer "
                     "%s (subscription %s) left at Stripe: no Stripe key "
                     "configured", U, user.stripe_customer_id,
                     user.stripe_subscription_id)
    except Exception as e:  # noqa: BLE001 - retried with the purge
        raise PurgeIncomplete("the subscription or the customer could not "
                              f"be removed at Stripe ({type(e).__name__})")
    counts["discount_redemption.user_id"] += DiscountRedemption.query.filter(
        DiscountRedemption.user_id == U).update(
        {DiscountRedemption.user_id: None}, synchronize_session=False)
    # One trial per card (#697): the card's mark stays without the account
    # (a keyed hash and a date), so the card gets no second trial.
    from backend.utils.trial_cards import detach_for_purge
    counts["trial_card.user_id"] += detach_for_purge(U)
    # The counts behind the checkout and sync limits (#697) go.
    from backend.models import BillingRequest
    counts["billing_request"] += BillingRequest.query.filter(
        BillingRequest.user_id == U).delete(synchronize_session=False)
    counts["discount_code.created_by_id"] += DiscountCode.query.filter(
        DiscountCode.created_by_id == U).update(
        {DiscountCode.created_by_id: None}, synchronize_session=False)
    counts["discount_code_attempt"] += DiscountCodeAttempt.query.filter(
        DiscountCodeAttempt.user_id == U).delete(synchronize_session=False)
    counts["checkout_session"] += CheckoutSession.query.filter(
        CheckoutSession.user_id == U).delete(synchronize_session=False)
    # Referrals (#439): the row stays for the other account's history,
    # without the deleted one. A free week kept for the account
    # (REFERRAL_REWARD "week") goes with it.
    counts["referral.owed_week"] += Referral.query.filter(
        Referral.inviter_id == U, Referral.inviter_reward == "owed").update(
        {Referral.inviter_reward: "skipped_deleted"},
        synchronize_session=False)
    counts["referral.inviter_id"] += Referral.query.filter(
        Referral.inviter_id == U).update(
        {Referral.inviter_id: None}, synchronize_session=False)
    counts["referral.friend_id"] += Referral.query.filter(
        Referral.friend_id == U).update(
        {Referral.friend_id: None}, synchronize_session=False)
    # Invites (#439): the account's own. An open one is withdrawn, and the
    # handle or address of every one is deleted (the people it named may
    # never have signed up); the row and its state stay, without the
    # account, for a referral that points to it.
    counts["invite.withdrawn"] += Invite.query.filter(
        Invite.inviter_id == U, Invite.state == "open").update(
        {Invite.state: "withdrawn", Invite.ended_at: datetime.utcnow()},
        synchronize_session=False)
    counts["invite.inviter_id"] += Invite.query.filter(
        Invite.inviter_id == U).update(
        {Invite.inviter_id: None, Invite.target: None,
         Invite.target_x_id: None},
        synchronize_session=False)

    # First letters (experiment): an invitation is the founder's record
    # (states and his letter); it stays, without the account, closed
    # first so that nobody ever accepts it again. A cohort whose founder
    # deletes the account stays without its owner.
    from backend.models import Cohort, CohortInvitation
    from backend.utils.cohort import close_for_deleted_account
    # Its reading record goes with the account it was made for or bound
    # to (utils/letter_tracking).
    from backend.utils.letter_tracking import delete_for_account
    counts["letter_event"] += delete_for_account(U, user.twitter_id)
    counts["cohort_invitation.closed"] += close_for_deleted_account(
        U, now, x_id=user.twitter_id)
    counts["cohort_invitation.user_id"] += CohortInvitation.query.filter(
        CohortInvitation.user_id == U).update(
        {CohortInvitation.user_id: None,
         CohortInvitation.reflection_node_id: None,
         CohortInvitation.reflection_reply_node_id: None},
        synchronize_session=False)
    counts["cohort.owner_user_id"] += Cohort.query.filter(
        Cohort.owner_user_id == U).update(
        {Cohort.owner_user_id: None}, synchronize_session=False)
    # An uninvited person's first question's record (ids and times; its
    # thread went with the account's nodes).
    from backend.utils.signup_reflection import forget_for_purge
    counts["signup_reflection"] += forget_for_purge(U)

    handles = {(user.username or "").lower()}
    handles.update(h for (h,) in db.session.query(
        UsernameHistory.old_username).filter(UsernameHistory.user_id == U))
    for model, key in ((UsernameHistory, "username_history"),
                       (ApiToken, "api_token"),
                       # The clipper's Connect codes (A.175): minutes long.
                       (ClipperConnectCode, "clipper_connect_code"),
                       (ChangelogReadState, "changelog_read_state")):
        counts[key] += model.query.filter(model.user_id == U).delete(
            synchronize_session=False)
    db.session.flush()

    left = references_to_user(U)
    if left:
        raise PurgeIncomplete("references to the account still left: "
                              + ", ".join(f"{k}={v}"
                                          for k, v in sorted(left.items())))

    email = user.email if notify else None
    if reserve_handles:
        _reserve_usernames(handles, now)
        counts["released_username"] += len([h for h in handles if h])
    db.session.expunge(user)
    counts["user"] += User.query.filter(User.id == U).delete(
        synchronize_session=False)
    db.session.flush()

    def after_commit():
        try:
            from backend.utils import public_cache
            paths = {"/sitemap.xml"}
            for h in handles:
                paths.update(public_cache.handle_paths(h))
            public_cache.invalidate(*paths)
        except Exception as e:  # noqa: BLE001 - the TTL bounds it
            logger.warning("account deletion of user %s: public page cache "
                           "not dropped (%s)", U, type(e).__name__)
        if email:
            from backend.utils.email import send_account_deleted_email
            send_account_deleted_email(email)

    logger.warning("Account of user %s deleted", U)
    return dict(counts), after_commit


def release_expired_usernames(now=None):
    """Forget handles whose reservation is over (the beat calls it).
    Returns how many rows went."""
    now = now or _now()
    n = ReleasedUsername.query.filter(
        ReleasedUsername.reserved_until <= now).delete(
        synchronize_session=False)
    db.session.commit()
    return n
