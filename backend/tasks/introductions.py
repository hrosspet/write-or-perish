"""Introductions (INTRODUCTIONS_V1): the background jobs. The work of the
two that ask a model is in utils/introduction_jobs.py, of the one that
hands over the next request in utils/introduction_requests.py; here is
only what a task adds: the app context, and a job that broke shown as
failed at once (one whose worker was killed is failed later, when it is
next read).

A job whose row is no longer its own (failed as stale, replaced by the
person's own text, hidden by "Delete all my content") saves nothing.
"""
import logging

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.utils import introduction_jobs as jobs

logger = logging.getLogger(__name__)


def _run(work, fail, name, *args):
    with flask_app.app_context():
        if not jobs.introductions_on():
            return "off"
        try:
            return work(*args)
        except jobs.Gone:
            db.session.rollback()
            return "gone"
        except Exception:
            db.session.rollback()
            logger.exception("Introductions: %s %s failed", name, args[0])
            fail(*args)
            raise


@celery.task(name="backend.tasks.introductions.run_search")
def run_search(search_id):
    return _run(jobs.run_search, jobs.fail_search, "search", search_id)


@celery.task(name="backend.tasks.introductions.draft_message")
def draft_message(introduction_id, run):
    return _run(jobs.run_message, jobs.fail_message, "message",
                introduction_id, run)


@celery.task(name="backend.tasks.introductions.next_requests")
def next_requests():
    """Beat: whoever waits behind a request that ended without an answer
    gets their turn (introduction_requests.move_on)."""
    from backend.utils import introduction_requests as requests
    with flask_app.app_context():
        return requests.move_on()
