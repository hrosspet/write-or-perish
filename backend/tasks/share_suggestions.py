"""Share suggestions (SHARE_SUGGEST_V1): the background job. The work is in
utils/share_looks.py; here is only what a task adds: the app context, and a
look that broke shown as failed at once (one whose worker was killed is
failed later, when it is next read)."""
import logging

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.utils import share_looks

logger = logging.getLogger(__name__)


@celery.task(name="backend.tasks.share_suggestions.look")
def look(look_id):
    with flask_app.app_context():
        if not share_looks.suggestions_on():
            return "off"
        try:
            return share_looks.run_look(look_id)
        except share_looks.Gone:
            db.session.rollback()
            return "gone"
        except Exception as e:
            db.session.rollback()
            # The type only: a message can hold what was read.
            logger.error("Share suggestions: look %s failed (%s)", look_id,
                         type(e).__name__)
            share_looks.fail_look(look_id)
            raise
