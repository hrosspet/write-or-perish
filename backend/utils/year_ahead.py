"""A look back that is there before anybody asks for it (YEAR_V1, A.232;
docs/YOUR-YEAR.md, "Ready in advance").

Once a year is over, Loore makes it by itself for whoever has a whole one
(year_entries.span "year") and none made yet:

* who wrote something in the last WROTE_WITHIN: by the command
  ``flask make-years <year>`` (backend/year_cli.py), one after the other;
* everybody else, when they next open Loore (``on_open``).

Both go through ``why_not``, the gates of work in the background: the
account's access, the current terms accepted, its AI usage, the pause
switch, a running import, the usage limit, and the person's own model and
provider. Which entries are read is year_entries.may_be_read's, as at the
person's press.

Such a making has ``YearReview.by_itself``. Its cost is booked on the
person, like the profile's, and it blocks nobody: when it cost more than a
dollar, their limit is raised once by what it cost (utils/spend, "The
one-time increase"), and nobody gets one who has not that dollar left. So
whoever is at their limit gets theirs when it has lifted, at their next
opening. A long year is read as provider batches, which can take hours
(utils/year_windows).

When it fails, the person is told nothing; it is tried again once,
AGAIN_AFTER or more later, and then no more. Who
deleted their look back on a year (a row in state "deleted" stays) gets no
other one by itself. The page's button works at any time, as it does for
everybody, and what it makes counts toward their usage.
"""
import logging
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy import exists

from backend.extensions import db
from backend.models import Node, User, YearReview
from backend.utils import year_entries as ye
from backend.utils import year_page as yp

logger = logging.getLogger(__name__)

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# The command makes years for people who wrote within this time.
WROTE_WITHIN = timedelta(days=30)
# A making that failed is tried again once, this long after it began or
# later; and an opening of Loore looks at most once in this time.
AGAIN_AFTER = timedelta(hours=12)
TRIES = 2
# Tokens in a year, as Loore counts them (Node.token_count). Below this
# there is hardly anything to look back on: nothing is made in advance, and
# What's new says nothing. The page has its button all the same.
FROM_TOKENS = 3_000

OPENED_KEY = "loore:year:opened:{user_id}"
COMMAND_KEY = "loore:year:command"
# How long the command's key lives without a step. A step that finds it
# expired takes it again, so this only has to outlast most waits.
COMMAND_TTL = 3 * 3600


def switched_off():
    """Whether Loore makes no year by itself at all: YEAR_V1 is off, or
    its background work for people is paused (PROFILE_UPDATES_PAUSED)."""
    return not yp.enabled() or bool(
        current_app.config.get("PROFILE_UPDATES_PAUSED"))


def is_over(user, year, now=None):
    """Whether *year* has ended where *user* is: before, days would be
    missing."""
    return ye.now_local(user, now).year > year


def enough_written(user, year):
    """Whether *year* holds enough for a look back nobody asked for."""
    return sum(ye.sizes(user, year).values()) >= FROM_TOKENS


def _rows(user_id, year):
    return YearReview.query.filter_by(user_id=user_id, year=year)


def _of_the_rows(user_id, year, now=None):
    """What the person's makings of *year* say against another one, or
    None."""
    rows = _rows(user_id, year).order_by(YearReview.id).all()
    for state, why in (("done", "made"), ("deleted", "deleted"),
                       *((s, "under_way") for s in yp.UNDER_WAY)):
        if any(row.state == state for row in rows):
            return why
    failed = [r for r in rows if r.state == "failed" and r.by_itself
              and r.error != yp.ACCOUNT]
    if len(failed) >= TRIES:
        return "failed"
    if failed and (now or datetime.utcnow()) - failed[-1].created_at \
            < AGAIN_AFTER:
        return "later"
    return None


def why_not(user, year, look=False):
    """Why Loore does not make *year* for *user* by itself at this moment:
    a key of WHY, or None when it does. With *look* nothing is written: a
    making whose worker died counts as under way."""
    from backend.routes.dashboard import _terms_up_to_date
    from backend.tasks.profile_batch import import_settling
    from backend.utils.spend import (
        AHEAD_RAISES_FROM_USD, ceiling_reached, refresh_spend_carry)
    from backend.utils.year_making import YearFailed, model_for
    if not look:
        for row in _rows(user.id, year).filter(
                YearReview.state.in_(yp.UNDER_WAY)).all():
            yp.settle(row)
    why = _of_the_rows(user.id, year)
    if why is not None:
        return why
    if User.profile_eligible_query().filter(
            User.id == user.id).first() is None:
        return "no_access"
    if ye.span(user, year)["kind"] != "year":
        return "no_year"
    if not enough_written(user, year):
        return "too_little"
    if not _terms_up_to_date(user):
        return "terms"      # asked for first when they open Loore
    if import_settling(user):
        return "importing"
    if not look:
        refresh_spend_carry(user, current_app.config)
    why = yp.refusal(user)
    if why is not None:
        return "capped" if why == "capped" else "no_access"
    if ceiling_reached(user, current_app.config,
                       int(AHEAD_RAISES_FROM_USD * 1_000_000)):
        return "capped"
    try:
        model_for(user)
    except YearFailed:
        return "no_model"
    return None


def begin(user_id, year):
    """The id of a new making of Loore's own, or None when another one, a
    press or a deletion came first: of two that start it at one moment one
    does."""
    try:
        with yp.changing(user_id):
            if _of_the_rows(user_id, year) is not None \
                    or YearReview.query.filter(
                        YearReview.user_id == user_id,
                        YearReview.state.in_(yp.UNDER_WAY)
                    ).first() is not None:
                return None
            row = YearReview(user_id=user_id, year=year, state="waiting",
                             by_itself=True)
            db.session.add(row)
            db.session.flush()
            row_id = row.id
    except yp.YearBusy:
        return None
    return row_id


# ── The command ─────────────────────────────────────────────────────────

def _wrote_lately():
    """Users who wrote something themselves within WROTE_WITHIN, as the
    admin's Activity tab counts writing: typed or spoken, not imported."""
    from backend.utils.activity import write_filters
    return User.query.filter(exists().where(
        *write_filters(User.id),
        Node.created_at >= datetime.utcnow() - WROTE_WITHIN))


def start_command(year):
    """Begin the command's work in the background queue. One that goes on
    already ends after the person it is at, so there are never two."""
    from uuid import uuid4
    from backend.tasks.year import make_years
    from backend.utils import run_locks
    token = uuid4().hex
    run_locks.RunLock(COMMAND_KEY, token, COMMAND_TTL).take_over()
    make_years.delay(year, token)


def still_mine(token):
    """Whether the command that has *token* is the one given last."""
    from backend.utils import run_locks
    lock = run_locks.RunLock(COMMAND_KEY, token, COMMAND_TTL)
    lock.adopt()
    try:
        lock.beat()
    except run_locks.RunLockLost:
        return False
    return True


def next_one(year, after=0):
    """(user id, row id) of the next person the command makes *year* for,
    by account number above *after*, with the making begun; None when
    nobody is left. What is made already is told from the rows, so the
    command can be stopped and run again."""
    ids = [i for (i,) in _wrote_lately().filter(User.id > after).order_by(
        User.id).with_entities(User.id)]
    for user_id in ids:
        try:
            user = db.session.get(User, user_id)
            if user is None or not is_over(user, year) \
                    or why_not(user, year) is not None:
                continue
            row_id = begin(user_id, year)
        except Exception as e:  # noqa: BLE001 - the others get theirs
            from backend.utils import soft_limit
            from backend.utils.error_privacy import describe_exception
            db.session.rollback()
            soft_limit.reraise(e)
            logger.error("Year of user %s passed over: %s", user_id,
                         describe_exception(e))
            continue
        if row_id is not None:
            return user_id, row_id
    return None


# ── Opening Loore ───────────────────────────────────────────────────────

def on_open(user):
    """The person opened Loore (GET /api/updates, which the web and the
    apps ask once at the start): the last year is begun for them in the
    background, if it is over and there is one to make. Here only what is
    cheap is asked; the rest is the task's. Never raises."""
    from backend.utils.error_privacy import describe_exception
    user_id = user.id
    try:
        _begin_on_open(user)
    except Exception as e:  # noqa: BLE001 - Loore opens all the same
        db.session.rollback()
        logger.error("Year of user %s not looked at: %s", user_id,
                     describe_exception(e))


def _begin_on_open(user):
    from backend.utils import run_locks
    from backend.utils.privacy import account_allows_ai
    if switched_off() or not account_allows_ai(user):
        return
    # The page's year. In December that is the one that goes on: nothing
    # begins, and an older year is made at the button only.
    year = ye.current_year(user)
    if not is_over(user, year) or _rows(user.id, year).filter(
            YearReview.state.in_(("done", "deleted"))).with_entities(
                YearReview.id).first() is not None:
        return
    turn = run_locks.RunLock(OPENED_KEY.format(user_id=user.id), "opened",
                             AGAIN_AFTER.total_seconds())
    if not turn.acquire() or not turn.locked:
        return
    from backend.tasks.year import make_ahead
    try:
        make_ahead.delay(user.id, year)
    except Exception:
        turn.release()      # the next opening tries again
        raise


# ── Looking only ────────────────────────────────────────────────────────

# What the command says about whom it leaves alone.
WHY = {
    "made": "have one already",
    "deleted": "deleted theirs",
    "under_way": "one is being made right now",
    "failed": "failed twice, not tried again",
    "later": "failed once, tried again later",
    "terms": "have not accepted the current terms; theirs is made when "
             "they have, and open Loore",
    "importing": "an import is running or has just ended",
    "too_little": f"wrote fewer than {FROM_TOKENS:,} tokens that year",
    "capped": "have reached their usage limit, or nearly",
    "no_model": "their model is not available",
}


def look(year):
    """What ``make-years`` would do, in numbers: {"command", "on_opening"}
    as lists of year_making.estimate, one for each person, "not_over"
    (how many of all these have not reached the end of the year), and
    "left" ({why: people with a whole year who get none}). Reads dates and
    token counts, opens no entry and writes nothing."""
    from backend.utils.year_making import estimate
    lately = {i for (i,) in _wrote_lately().with_entities(User.id)}
    out = {"command": [], "on_opening": [], "not_over": 0, "left": {}}
    ids = [i for (i,) in User.profile_eligible_query().order_by(
        User.id).with_entities(User.id)]
    for user_id in ids:
        user = db.session.get(User, user_id)
        why = why_not(user, year, look=True)
        if why in ("no_year", "no_access"):
            continue
        if why is not None:
            out["left"][why] = out["left"].get(why, 0) + 1
            continue
        out["not_over"] += not is_over(user, year)
        out["command" if user_id in lately else "on_opening"].append(
            estimate(user, year))
    return out
