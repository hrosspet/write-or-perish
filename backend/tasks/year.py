"""Your year (YEAR_V1, A.232): one making of somebody's year, in the
background (utils/year_making; docs/YOUR-YEAR.md).

The person starts it (routes/year.py, ``make_year``), or Loore does once
the year is over (utils/year_ahead: ``make_ahead`` for one person who opened
Loore, ``make_years`` for one after the other). It ends as a saved year, or
as a row that says why it stopped. A message delivered twice finds the row
past "waiting" and does nothing.

A long year made in advance ends its run when a batch of it is out
(utils/year_windows); ``collect_year_batches`` sends it on through
``make_year`` when the answers are there.

One run for each person at a time. A year deleted while it was made still
holds the lock until its last request returns; a new one started meanwhile
waits for that."""
import json
import logging
from datetime import datetime

from flask import current_app

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.models import User, YearReview

logger = logging.getLogger(__name__)

# How long a run waits before it asks for the lock again. It gives up when
# the row is no longer "waiting" (year_page.WAITING_FOR), or here.
LOCK_RETRY_SECONDS = 20
LOCK_RETRIES = 360      # two hours


def _stop(row_id, code, account=False):
    """The run is over without a year. When nobody could have had one
    (*account*, year_making.YearFailed), one that Loore began by itself
    does not count as a try (year_page.ACCOUNT)."""
    from backend.utils import year_page as yp
    from backend.utils.year_windows import anything_read
    db.session.rollback()
    row = db.session.get(YearReview, row_id, populate_existing=True)
    if yp.under_way(row):
        if not anything_read(row):
            row.work = None
        row.state, row.step = "failed", None
        row.error = yp.ACCOUNT if account and row.by_itself else code
        db.session.commit()


def _run(row):
    from backend.utils import year_entries as ye
    from backend.utils import year_making as ym
    from backend.utils import year_page as yp
    from backend.utils import year_windows as yw
    from backend.utils.privacy import (
        X_API_INPUT, X_API_PROVENANCES, x_api_account)
    from backend.utils.spend import ahead_ref
    row_id, user_id, year = row.id, row.user_id, row.year
    # Goes on after a batch: a part of it is read and paid for.
    goes_on = row.by_itself and bool(row.work)
    cost_ref = ahead_ref(year, row_id) if row.by_itself else None

    def may_go_on():
        """Before every request. A year deleted while it is made, or one
        marked stopped, sends nothing more; so does an account whose
        content is being deleted, that is gone, or that turned AI off."""
        state = db.session.query(YearReview.state).filter_by(
            id=row_id).scalar()
        if state != "running":
            raise ym.YearFailed("stopped")
        user = db.session.get(User, user_id, populate_existing=True)
        code = "stopped" if user is None else yp.refusal(user)
        if code == "capped" and goes_on:
            # What it costs in all is added to their limit (utils/spend).
            code = None
        if code is None and making is not None and ym.provider_of(
                ym.model_for(user)) != making.provider:
            # The person chose a model of another provider meanwhile: what
            # is not sent yet does not go to the one before.
            code = "stopped"
        if code is not None:
            raise ym.YearFailed(code)

    def on_step(step):
        YearReview.query.filter_by(id=row_id, state="running").update(
            {"step": step})
        db.session.commit()

    making = long = None
    may_go_on()
    user = db.session.get(User, user_id)
    read_at = datetime.utcnow()
    if not row.work:
        row.read_nodes = json.dumps(sorted(ye.sizes(user, year)))
        db.session.commit()
    entries = ye.collect(user, year)
    if len(entries) < ye.MIN_ENTRIES:
        raise ym.YearFailed("too_little")
    making = ym.Making(user, year, on_step=on_step, may_go_on=may_go_on,
                       cost_ref=cost_ref)
    entries, left_out = ym.within_limits(making, entries)
    work = yw.work_for(row, making, entries, left_out)
    if work is not None:
        long = yw.LongYear(making, row, entries, work)
        if not long.read():
            return "batched"
        entries, left_out = long.entries, work["left_out"]
    before = yp.latest_done(user_id, year)
    earlier = yp.content_of(before)["sections"] if before else []
    data = ym.write_year(
        making, entries, left_out, earlier=earlier,
        whole_now=lambda sections: yp.whole_now(making.user(), sections),
        choose=long and long.choose)
    data["unread"] = bool(long and long.unread())
    may_go_on()
    from_x = x_api_account(user_id) or any(
        e.provenance in X_API_PROVENANCES for e in entries)
    yp.finish(row_id, making.user(), data, read_at, model_id=making.chat,
              unlicensed_input=X_API_INPUT if from_x else None, work=None)
    return "done"


def make(row_id):
    """The run, or None while another run of this person's holds the
    lock. Returns "done", "batched", or why it stopped: a key of
    year_page.FAILURES, or "account" (year_making.YearFailed)."""
    from backend.utils import run_locks, soft_limit
    from backend.utils import year_page as yp
    from backend.utils.spend import unblock_after_making
    from backend.utils.year_making import YearFailed
    row = db.session.get(YearReview, row_id)
    if row is None or row.state != "waiting":
        return "nothing to do"
    user_id, by_itself = row.user_id, row.by_itself
    lock = run_locks.RunLock(
        yp.RUN_KEY.format(user_id=user_id), f"year-{row_id}", yp.RUN_TTL)
    if not lock.acquire():
        return None
    try:
        with run_locks.heartbeat(lock, yp.RUN_BEAT_EVERY):
            # A run can be sent twice (year_page.settle): the one that
            # finds it waiting makes it.
            mine = YearReview.query.filter_by(
                id=row_id, state="waiting").update({
                    "state": "running", "step": "reading",
                    "started_at": datetime.utcnow()})
            db.session.commit()
            return _run(row) if mine else "nothing to do"
    except YearFailed as e:
        _stop(row_id, e.code, account=e.account)
        logger.info("Year %s stopped: %s", row_id, e.code)
        return yp.ACCOUNT if e.account else e.code
    except Exception as e:  # noqa: BLE001 - the page says it stopped
        from backend.utils.error_privacy import describe_exception
        _stop(row_id, "stopped")
        soft_limit.reraise(e)
        logger.error("Year %s failed: %s", row_id, describe_exception(e))
        raise
    finally:
        lock.release()
        user = db.session.get(User, user_id) if by_itself else None
        if user is not None:
            unblock_after_making(user, current_app.config)


@celery.task(bind=True, name="backend.tasks.year.make_year",
             max_retries=LOCK_RETRIES)
def make_year(self, row_id):
    with flask_app.app_context():
        done = make(row_id)
        if done is None and self.request.retries < LOCK_RETRIES:
            raise self.retry(countdown=LOCK_RETRY_SECONDS)
        if done is None:
            _stop(row_id, "stopped")
        return done or "running elsewhere"


# ── By itself (utils/year_ahead) ────────────────────────────────────────

def _make_begun(row_id):
    """``make`` for a year Loore began by itself. When another run of the
    person's goes on, this one makes room and does not wait."""
    done = make(row_id)
    if done is None:
        YearReview.query.filter_by(id=row_id, state="waiting").delete()
        db.session.commit()
    return done or "running elsewhere"


def ahead(user_id, year):
    """The year of one person who opened Loore, if there is one to
    make."""
    from backend.utils import year_ahead
    user = db.session.get(User, user_id)
    if user is None or year_ahead.switched_off() \
            or not year_ahead.is_over(user, year):
        return "nothing to do"
    why = year_ahead.why_not(user, year)
    if why is not None:
        return why
    row_id = year_ahead.begin(user_id, year)
    return "nothing to do" if row_id is None else _make_begun(row_id)


def next_of_all(year, token, after=0):
    """``flask make-years``: the year of the next person with an account
    number above *after*, then a message for the one after them, so that
    other background work gets its turn in between. It ends when nobody is
    left, when the command was given again (*token*), when the pause
    switch is on, or when the provider refuses Loore's account. A message
    lost with its worker ends it too. Given again, the command goes on
    where it was."""
    from backend.utils import year_ahead
    from backend.utils.year_page import ACCOUNT
    if year_ahead.switched_off():
        return "switched off"
    if not year_ahead.still_mine(token):
        return "the command was given again"
    begun = year_ahead.next_one(year, after)
    if begun is None:
        logger.info("Years %s: nobody is left", year)
        return "nobody is left"
    user_id, row_id = begun
    done = None
    try:
        done = _make_begun(row_id)
    finally:
        if done == ACCOUNT:
            logger.error("Years %s stop here: the provider refuses Loore's "
                         "account", year)
        else:
            make_years.delay(year, token, user_id)
    return done


@celery.task(name="backend.tasks.year.make_ahead")
def make_ahead(user_id, year):
    with flask_app.app_context():
        return ahead(user_id, year)


@celery.task(name="backend.tasks.year.make_years")
def make_years(year, token, after=0):
    with flask_app.app_context():
        return next_of_all(year, token, after)


@celery.task(name="backend.tasks.year.collect_year_batches")
def collect_year_batches():
    """Every minute (celery_app's beat): the batches of long years."""
    from backend.utils import year_windows
    with flask_app.app_context():
        return year_windows.collect()
