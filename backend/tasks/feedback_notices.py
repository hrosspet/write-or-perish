"""The admin's email for each new private feedback entry
(utils/feedback_notice), sent in the background so that the commit that
saved the entry never waits for the mail server. It carries only the
entry ids and never reads the text."""
import logging

from backend.celery_app import celery, flask_app

logger = logging.getLogger(__name__)


@celery.task
def notify_new_feedback(ids):
    """One email per id. A failure is logged: the feedback is saved and
    the admin panel lists it anyway."""
    with flask_app.app_context():
        try:
            from backend.utils.feedback_notice import notify_ids
            notify_ids(ids)
        except Exception:  # noqa: BLE001 - a notice; the entry is saved
            logger.exception("Private feedback notice failed")
