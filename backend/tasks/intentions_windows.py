"""First letters (experiment, COHORT_V1): the letter screen's intentions
read in windows (#846, utils/intentions_windows.py).

* ``render_intentions_windows``: plans and renders one run's windows of
  the account's public posts and sends them through the Batch API; when
  its render budget is used, it queues itself again for the rest. The
  beat (tasks/letter_drafts.poll_letter_drafts) collects the windows,
  sends the merge, collects it and saves the list. Nobody waits for it.
"""
import logging

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.utils import intentions_windows as iw

logger = logging.getLogger(__name__)


@celery.task(name="backend.tasks.intentions_windows.render_intentions_windows")
def render_intentions_windows(draft_id, run_id, part=0):
    with flask_app.app_context():
        try:
            return iw.render(draft_id, run_id, part)
        except Exception as e:  # noqa: BLE001 - the step says it failed
            db.session.rollback()
            logger.exception("Letter draft %s: intentions windows failed",
                             draft_id)
            try:
                iw.render_failed(draft_id, run_id, e)
            except Exception:  # noqa: BLE001 - the beat's timeout ends it
                db.session.rollback()
                logger.exception("Letter draft %s: the failed run was not "
                                 "recorded", draft_id)
            raise
