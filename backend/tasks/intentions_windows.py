"""Intentions runs (utils/intentions_windows.py, A.157, A.161): every
intentions list is made by one run that reads the account's writing in
windows and merges their lists with the person's own.

* ``render_intentions_windows``: plans and renders one run's windows and
  sends them through the Batch API; when its render budget is used, it
  queues itself again for the rest.
* ``poll_intentions_runs`` (the beat, every minute): collects the
  windows, sends the merge, collects it and saves the list. Nobody waits
  for a run. One query when no run is under way.
"""
import logging

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.utils import intentions_windows as iw

logger = logging.getLogger(__name__)


@celery.task(name="backend.tasks.intentions_windows.render_intentions_windows")
def render_intentions_windows(run_id, part=0):
    with flask_app.app_context():
        try:
            return iw.render(run_id, part)
        except Exception as e:  # noqa: BLE001 - the run says it failed
            db.session.rollback()
            logger.exception("Intentions run %s: windows failed", run_id)
            try:
                iw.render_failed(run_id, e)
            except Exception:  # noqa: BLE001 - the beat's timeout ends it
                db.session.rollback()
                logger.exception("Intentions run %s: the failure was not "
                                 "recorded", run_id)
            raise


@celery.task(name="backend.tasks.intentions_windows.poll_intentions_runs")
def poll_intentions_runs():
    with flask_app.app_context():
        return iw.poll()
