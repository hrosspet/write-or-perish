"""First letters (experiment, COHORT_V1): the founder's notice about an
account that came through an invitation's link without being the person
invited (utils/cohort.came_through). In the background, so that the
Community Archive lookup never holds up the sign-in. No model call.
"""
import logging

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.utils import cohort as ch

logger = logging.getLogger(__name__)


@celery.task
def notify_came_through(user_id):
    """utils/cohort.send_came_through_notice for *user_id*. A failure is
    logged: the account waits on the waiting list anyway, and Admin ->
    Cohorts lists it."""
    with flask_app.app_context():
        try:
            return ch.send_came_through_notice(user_id)
        except Exception:  # noqa: BLE001 - a notice; the account waits anyway
            logger.exception("Came-through notice for user %s failed",
                             user_id)
            db.session.rollback()
            return False
