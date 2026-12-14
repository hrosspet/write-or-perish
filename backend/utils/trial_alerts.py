"""Trials of accounts that were not prepared in advance: a daily count,
an email to the admin above one number, and the waiting list from a
higher one.

Peter, 2026-11-23: "I'd limit number of trials for accounts outside of CA
per day in the proposed two level limit. One -> email me. A higher one ->
hard stop, put them on a waiting list as it was in Alpha."

Each trial may use up to SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD of model cost
before anything is paid, and a trial is given once per account and once
per card (utils/trial_cards). Both levels look at the last 24 hours and
only at accounts that were not prepared in advance (``prepared_ahead``).
Nothing here runs while payments are off.

* The email (``check_trials_started``, hourly from tasks/spend_monitor):
  more than OUTSIDE_TRIALS_EMAIL_PER_DAY such accounts started a trial in
  the last 24 hours. Once per UTC day, counts only, nothing is stopped.
* The waiting list (``held_at_gate``, from the request gate through
  utils/approval.let_in_at_gate): from OUTSIDE_TRIALS_HOLD_PER_DAY places
  taken in the last 24 hours, a new account that was not prepared in
  advance is not let in at its first request. It waits for the admin's
  approval exactly as every new account did before payments: both apps
  show the waiting page, the admin gets the "New signup" email that asks
  for approval, and Activate (or Activate & Welcome) in the Users tab
  lets it in to the step where the trial starts. It keeps waiting when
  the day's count falls again (``User.approval_hold_at``): the admin
  decides, as before payments. The first time in a UTC day that an
  account is held, the admin gets one email saying so
  (``_tell_admin_of_hold``), with counts only.

A place (``outside_places_since``) is such an account that started a
trial in the window, or that the gate let in during the window and that
has not started one yet. The second kind is counted because the account
is decided at the gate and its trial starts later, at Stripe: counting
only the trials already started would let in any number of accounts in
the minutes before their trials begin. An account that is let in is
never put back: the count is taken once, at its first request.

Never held by the day's number: an account prepared in advance; an
account that is approved already (by the admin, or let in earlier);
anything while payments are off.

With payments and COHORT_V1 on and UNINVITED_FREE_PERIOD off (Peter,
2026-12-14: "with the switch off uninvited people should go to the
waiting list"), every new account without a letter waits from its first
request, a prepared one too (free_period.waits_without_letter; a prepared
account the pre-fill approved ahead is held at its first sign-in,
free_period.hold_prepared_at_sign_in). No card trial starts any more
(no checkout carries trial days), so with the switch on the places are
the accounts the gate let in.

An alpha tester's free month reaches Stripe as a trial too; it is given
by hand and is not counted.
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, text
from sqlalchemy.exc import IntegrityError

from backend.extensions import db

logger = logging.getLogger(__name__)

# HEURISTICS (both read from the environment, backend/config.py; 0 turns
# the level off).
# The email: more than this many trials of accounts not prepared in
# advance, started in 24 hours. 10 is Peter's number (2026-11-23). The
# accounts that signed up by themselves before the Beta numbered 26 over
# several weeks, so more than 10 in one day is unusual; the email is one
# message a day and stops nothing.
OUTSIDE_TRIALS_EMAIL_PER_DAY = 10
# The waiting list: from this many places taken in 24 hours. Twice the
# email's number; with the trial's ceiling at $30, 20 trials can cost
# $600 at most before a first payment.
OUTSIDE_TRIALS_HOLD_PER_DAY = 20
TRIALS_STARTED_WINDOW = timedelta(hours=24)

# TrialAlert.kind: the two emails, each at most once per UTC day.
KIND_TRIALS = "trials"
KIND_HOLD = "hold"

# The first key of the advisory lock under which a new account's place is
# counted and taken (as utils/todo_lock: a fixed number, so it cannot
# collide with another advisory lock). One lock for all accounts: the
# count is over all of them.
_GATE_LOCK_NAMESPACE = 738001


def _config(config):
    if config is not None:
        return config
    from flask import current_app
    return current_app.config


def _number(config, name, default):
    value = _config(config).get(name)
    try:
        return int(default if value is None else value)
    except (TypeError, ValueError):
        return default


def email_above(config=None):
    return _number(config, "OUTSIDE_TRIALS_EMAIL_PER_DAY",
                   OUTSIDE_TRIALS_EMAIL_PER_DAY)


def hold_from(config=None):
    return _number(config, "OUTSIDE_TRIALS_HOLD_PER_DAY",
                   OUTSIDE_TRIALS_HOLD_PER_DAY)


def prepared_ahead(user):
    """*user* was prepared in advance: the admin's Community Archive or X
    API pre-fill, a bundle load or scripts/load_user.py made it ready
    ahead of its owner. Each of them sets ``prefilled_at`` (every time)
    and ``prefilled_handle``; accounts pre-filled before ``prefilled_at``
    existed hold only the handle, and "Delete all my content" clears only
    the handle, so either one counts. The same test as the "Prepared in
    advance" line of the admin's signup email (utils/email)."""
    return bool(user is not None
                and (user.prefilled_handle or user.prefilled_at))


def _not_prepared_clause():
    from backend.models import User
    return and_(User.prefilled_handle.is_(None), User.prefilled_at.is_(None))


def outside_trials_started_since(since):
    """How many accounts not prepared in advance started a trial at or
    after *since* (naive UTC), the alpha testers' free month left out."""
    from backend.models import User
    return db.session.query(User.id).filter(
        User.subscription_trial_start >= since,
        User.alpha_free_granted_at.is_(None),
        _not_prepared_clause()).count()


def outside_places_since(since):
    """The places taken at or after *since*: accounts not prepared in
    advance that started a trial, and those the gate let in that have not
    started one yet."""
    from backend.models import User
    return db.session.query(User.id).filter(
        User.alpha_free_granted_at.is_(None),
        _not_prepared_clause(),
        or_(User.subscription_trial_start >= since,
            and_(User.subscription_trial_start.is_(None),
                 User.approved.is_(True),
                 User.let_in_at >= since))).count()


def waits_for_approval(user):
    """The gate put *user* on the waiting list and the admin has not
    approved it since."""
    return bool(user is not None and not user.approved
                and getattr(user, "approval_hold_at", None) is not None)


def _lock_gate():
    """One new account at a time counts the places and takes one: a
    PostgreSQL advisory lock for the rest of the transaction, released by
    the commit or rollback (as utils/llm_nodes._lock_new_replies; its
    holder counts, writes one row and commits). Other databases (SQLite
    in the tests) take no lock; the count still runs."""
    if db.session.get_bind().dialect.name != "postgresql":
        return
    db.session.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, 0)"),
        {"namespace": _GATE_LOCK_NAMESPACE})


def held_at_gate(user, now=None, config=None):
    """The request gate asks, for an account it is about to let in: does
    it wait for the admin's approval instead? True: it waits (set and
    committed here the first time). False: the caller lets it in within
    the same transaction, so its place is taken before the next account
    counts. Payments on only; the caller checked the rest (never
    approved, not blocked, not deleted)."""
    # The account itself, not flask-login's proxy for it.
    user = getattr(user, "_get_current_object", lambda: user)()
    if waits_for_approval(user):
        return True
    # UNINVITED_FREE_PERIOD off (Peter, 2026-12-14: "with the switch off
    # uninvited people should go to the waiting list"): every account
    # without a letter waits from the first sign-up, a prepared one too;
    # no count, and not the waiting-list email (its text is about the
    # day's number; the admin's "New signup" email asks for the approval).
    from backend.utils.free_period import waits_without_letter
    if waits_without_letter(user, config):
        now = now or datetime.utcnow()
        user.approval_hold_at = now
        db.session.commit()
        logger.info("New account %s without a letter waits for approval "
                    "(UNINVITED_FREE_PERIOD off)", user.id)
        return True
    limit = hold_from(config)
    if limit <= 0 or prepared_ahead(user):
        return False
    now = now or datetime.utcnow()
    _lock_gate()
    # Another request of the same account may have decided meanwhile.
    db.session.refresh(user)
    if user.approved:
        return False
    if waits_for_approval(user):
        return True
    if outside_places_since(now - TRIALS_STARTED_WINDOW) < limit:
        return False
    user.approval_hold_at = now
    db.session.commit()
    logger.warning(
        "New account %s waits for approval: %s places taken in 24 hours",
        user.id, limit)
    # After the commit, so outside the lock: the account waits whatever
    # happens to the email.
    _tell_admin_of_hold(now, config)
    return True


def waiting_accounts():
    """How many accounts the gate holds for approval now."""
    from backend.models import User
    return db.session.query(User.id).filter(
        User.approved.is_(False),
        User.approval_hold_at.isnot(None),
        User.deactivated_at.is_(None)).count()


def _tell_admin_of_hold(now, config=None, send_email=None):
    """One email to the admin the first time in a UTC day that the gate
    holds an account: the waiting list is in effect. The day is recorded
    first (one TrialAlert row of kind "hold"; of two requests at once only
    the one whose row is stored sends), so there is at most one such
    email a day, also when sending fails. Nothing here reaches the
    caller: a failure is logged and the account waits as it does anyway.
    Counts only, no account is named. Returns whether it sent."""
    from backend.models import TrialAlert
    try:
        day = now.strftime("%Y-%m-%d")
        if TrialAlert.query.filter_by(
                day=day, kind=KIND_HOLD).first() is not None:
            return False
        since = now - TRIALS_STARTED_WINDOW
        places = outside_places_since(since)
        db.session.add(TrialAlert(day=day, kind=KIND_HOLD, trials=places))
        try:
            db.session.commit()
        except IntegrityError:
            # Another request recorded the day a moment ago and sends.
            db.session.rollback()
            return False
        trials = outside_trials_started_since(since)
        waiting = waiting_accounts()
        cfg = _config(config)
        if send_email is None:
            from backend.utils.email import send_trials_hold_email
            send_email = send_trials_hold_email
        send_email(
            to_email=cfg.get("SPEND_ALERT_EMAIL") or "signup@loore.org",
            places=places, hold_from=hold_from(config), trials=trials,
            waiting=waiting)
        return True
    except Exception:
        logger.exception("Failed to send the waiting-list email")
        try:
            db.session.rollback()
        except Exception:
            pass
        return False


def check_trials_started(config, now=None, send_email=None):
    """Email the admin when more than OUTSIDE_TRIALS_EMAIL_PER_DAY
    accounts not prepared in advance started a trial in the last 24
    hours, at most once per UTC day. Commits the day's record after the
    email went out; a failed email is tried again at the next run.
    Returns a summary dict (the Celery task's result).

    `send_email` is injectable for tests; defaults to the real sender."""
    from backend.models import TrialAlert
    # The Beta's rules (payments on, or before the payment provider is
    # live): a protection of who is let in, read from Loore's own records.
    from backend.utils.subscriptions import beta_rules_apply
    if not beta_rules_apply(config):
        return {"status": "disabled"}
    above = email_above(config)
    if above <= 0:
        return {"status": "off"}
    now = now or datetime.utcnow()
    since = now - TRIALS_STARTED_WINDOW
    from backend.utils.free_period import signup_enabled
    if signup_enabled(config):
        # The uninvited sign-up's free period (Peter, 2026-12-11: "an
        # email to you above 10 new uninvited accounts a day"): such an
        # account starts no trial at Stripe (its free period starts at its
        # own Start, and nothing costs before it), so the email counts the
        # new accounts let in, the places the waiting list counts: an upper
        # bound of the periods that can start.
        return _check_new_accounts(config, now, since, above, send_email)
    count = outside_trials_started_since(since)
    summary = {"status": "ok", "trials": count,
               "alert_above": above, "alerted": False}
    if count <= above:
        return summary
    day = now.strftime("%Y-%m-%d")
    if TrialAlert.query.filter_by(
            day=day, kind=KIND_TRIALS).first() is not None:
        summary["status"] = "already_alerted"
        return summary
    if send_email is None:
        from backend.utils.email import send_trials_started_email
        send_email = send_trials_started_email
    try:
        send_email(
            to_email=config.get("SPEND_ALERT_EMAIL") or "signup@loore.org",
            trials=count, alert_above=above,
            places=outside_places_since(since), hold_from=hold_from(config),
            trial_limit_usd=float(
                config.get("SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD") or 0))
    except Exception:
        # Not recorded as sent: the next run tries again.
        logger.exception("Failed to send the trials-started email")
        summary["status"] = "email_failed"
        return summary
    db.session.add(TrialAlert(day=day, kind=KIND_TRIALS, trials=count))
    try:
        db.session.commit()
    except IntegrityError:
        # Another run recorded the day a moment ago.
        db.session.rollback()
    summary["alerted"] = True
    return summary


def _check_new_accounts(config, now, since, above, send_email=None):
    """check_trials_started while the uninvited sign-up's free period is
    on (UNINVITED_FREE_PERIOD): more than OUTSIDE_TRIALS_EMAIL_PER_DAY
    places taken in the last 24 hours (outside_places_since: accounts not
    prepared in advance let in, or that started a trial) send the admin
    one email that day, the same day's record as the trials' email.
    Counts only."""
    from backend.models import TrialAlert
    count = outside_places_since(since)
    summary = {"status": "ok", "accounts": count, "alert_above": above,
               "alerted": False}
    if count <= above:
        return summary
    day = now.strftime("%Y-%m-%d")
    if TrialAlert.query.filter_by(
            day=day, kind=KIND_TRIALS).first() is not None:
        summary["status"] = "already_alerted"
        return summary
    if send_email is None:
        from backend.utils.email import send_new_accounts_email
        send_email = send_new_accounts_email
    from backend.utils.spend import signup_limit_usd
    try:
        send_email(
            to_email=config.get("SPEND_ALERT_EMAIL") or "signup@loore.org",
            accounts=count, alert_above=above, hold_from=hold_from(config),
            free_days=int(config.get("SUBSCRIPTION_TRIAL_DAYS") or 14),
            limit_usd=signup_limit_usd(config),
            trials=outside_trials_started_since(since))
    except Exception:
        logger.exception("Failed to send the new-accounts email")
        summary["status"] = "email_failed"
        return summary
    db.session.add(TrialAlert(day=day, kind=KIND_TRIALS, trials=count))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
    summary["alerted"] = True
    return summary
