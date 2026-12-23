"""Your year (YEAR_V1, A.232): one making of somebody's year, in the
background (utils/year_making; docs/YOUR-YEAR.md).

Only the person starts it (routes/year.py). It ends as a saved year, or as
a row that says why it stopped, and is never started again by itself: a
message delivered twice finds the row past "waiting" and does nothing.

One run for each person at a time. A year deleted while it was made still
holds the lock until its last request returns; a new one started meanwhile
waits for that."""
import logging
from datetime import datetime

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.models import User, YearReview

logger = logging.getLogger(__name__)

# How long a run waits before it asks for the lock again. It gives up when
# the row is no longer "waiting" (year_page.WAITING_FOR), or here.
LOCK_RETRY_SECONDS = 20
LOCK_RETRIES = 360      # two hours


def _stop(row_id, code):
    db.session.rollback()
    row = db.session.get(YearReview, row_id)
    if row is not None and row.state in ("waiting", "running"):
        row.state, row.step, row.error = "failed", None, code
        db.session.commit()


def _refusal(user):
    """Why no (further) request may be made for *user* now, or None."""
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import user_is_capped
    from backend.utils.subscriptions import ai_replies_allowed
    if account_on_hold(user.id):
        return "changed"
    if not account_allows_ai(user):
        return "ai_off"
    if not ai_replies_allowed(user):
        return "no_access"
    if user_is_capped(user):
        return "capped"
    return None


def _run(row):
    from backend.utils import year_entries as ye
    from backend.utils import year_making as ym
    from backend.utils import year_page as yp
    from backend.utils.privacy import (
        X_API_INPUT, X_API_PROVENANCES, x_api_account)
    row_id, user_id, year = row.id, row.user_id, row.year

    def may_go_on():
        """Before every request. A year deleted while it is made, or one
        marked stopped, sends nothing more; so does an account whose
        content is being deleted, that is gone, or that turned AI off."""
        state = db.session.query(YearReview.state).filter_by(
            id=row_id).scalar()
        if state != "running":
            raise ym.YearFailed("stopped")
        user = db.session.get(User, user_id, populate_existing=True)
        code = "stopped" if user is None else _refusal(user)
        if code is None and making is not None and ym.provider_of(
                ym.models_for(user)[0]) != making.provider:
            # The person chose a model of another provider meanwhile: what
            # is not sent yet does not go to the one before.
            code = "stopped"
        if code is not None:
            raise ym.YearFailed(code)

    def on_step(step):
        YearReview.query.filter_by(id=row_id, state="running").update(
            {"step": step})
        db.session.commit()

    making = None
    may_go_on()
    user = db.session.get(User, user_id)
    read_at = datetime.utcnow()
    entries = ye.collect(user, year)
    if len(entries) < ye.MIN_ENTRIES:
        raise ym.YearFailed("too_little")
    making = ym.Making(user, year, on_step=on_step, may_go_on=may_go_on)
    before = yp.latest_done(user_id, year)
    earlier = yp.content_of(before)["passages"] if before else []
    data = ym.write_year(
        making, entries, earlier=earlier,
        whole_now=lambda passages: yp.whole_now(making.user(), passages))
    may_go_on()
    from_x = x_api_account(user_id) or any(
        e.provenance in X_API_PROVENANCES for e in entries)
    yp.finish(row_id, making.user(), data, read_at, model_id=making.chat,
              unlicensed_input=X_API_INPUT if from_x else None)
    return "done"


def make(row_id):
    """The run, or None while another run of this person's holds the
    lock."""
    from backend.utils import run_locks, soft_limit
    from backend.utils import year_page as yp
    from backend.utils.year_making import YearFailed
    row = db.session.get(YearReview, row_id)
    if row is None or row.state != "waiting":
        return "nothing to do"
    lock = run_locks.RunLock(
        yp.RUN_KEY.format(user_id=row.user_id), f"year-{row_id}",
        yp.RUN_TTL)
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
        _stop(row_id, e.code)
        logger.info("Year %s stopped: %s", row_id, e.code)
        return e.code
    except Exception as e:  # noqa: BLE001 - the page says it stopped
        from backend.utils.error_privacy import describe_exception
        _stop(row_id, "stopped")
        soft_limit.reraise(e)
        logger.error("Year %s failed: %s", row_id, describe_exception(e))
        raise
    finally:
        lock.release()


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
