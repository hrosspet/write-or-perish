"""First letters (experiment, COHORT_V1): the first reflection's first
message, written by the invited person's own model in the background
(utils/first_reflection.py).

* ``draft_first_message``: the founder's "Draft it" (Admin -> Cohorts and
  the letter screen). One request; the founder's page asks for its
  result.
* ``draft_opening``: the person pressed "Reflect" with no first message
  made ahead: the message is written into the reply their pages wait for.
"""
import logging

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.utils import first_reflection as fr

logger = logging.getLogger(__name__)


@celery.task(name="backend.tasks.first_reflection.draft_first_message")
def draft_first_message(job_id):
    with flask_app.app_context():
        try:
            return fr.run_job(job_id)
        except Exception:  # noqa: BLE001 - the request says it failed
            db.session.rollback()
            logger.exception("First message request %s failed", job_id)
            job = fr.FirstMessageDraft.query.filter_by(id=job_id).first()
            if job is not None and job.state == "drafting":
                fr._fail(job, "The request could not be made (an error on "
                              "the server). Draft it again.")
            raise


@celery.task(name="backend.tasks.first_reflection.draft_opening")
def draft_opening(invitation_id, node_id):
    with flask_app.app_context():
        try:
            return fr.run_opening(invitation_id, node_id)
        except Exception:  # noqa: BLE001 - the letter page offers Try again
            db.session.rollback()
            logger.exception("First message of invitation %s failed",
                             invitation_id)
            from backend.models import Node
            from backend.utils.error_privacy import REPLY_FAILED_TEXT
            node = db.session.get(Node, node_id)
            if node is not None and node.llm_task_status in (
                    "pending", "processing"):
                node.llm_task_status = "failed"
                node.llm_task_error = REPLY_FAILED_TEXT
                db.session.commit()
            raise
