"""First letters (experiment, COHORT_V1): the letter screen's background
work (utils/letter_drafts.py).

* ``generate_letter_draft``: one draft's request. It checks the privacy
  rule again, assembles the input (reads the Community Archive) and
  submits it as a one-item Anthropic batch. Nobody waits for it.
* ``poll_letter_drafts`` (beat, every minute): collects the batches that
  ended, brings the steps under way up to date and moves "Run steps 2-6"
  on. Nothing while COHORT_V1 is off; one query when no draft is at work.
"""
import logging

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.utils import letter_drafts as ld

logger = logging.getLogger(__name__)


@celery.task(name="backend.tasks.letter_drafts.generate_letter_draft")
def generate_letter_draft(draft_id, run_id):
    with flask_app.app_context():
        try:
            return ld.submit_generation(draft_id, run_id)
        except Exception:  # noqa: BLE001 - the draft says it failed
            db.session.rollback()
            logger.exception("Letter draft %s: generation failed", draft_id)
            draft = db.session.get(ld.LetterDraft, draft_id)
            if draft is not None and draft.run_id == run_id \
                    and draft.state == "generating" and not draft.batch_id:
                ld._fail_generation(draft, "The request could not be made "
                                           "(an error on the server).")
            raise


@celery.task(name="backend.tasks.letter_drafts.poll_letter_drafts")
def poll_letter_drafts():
    with flask_app.app_context():
        return ld.poll()
