"""Daily Celery beat task: look the server's locked Python packages and the
web app's locked packages up in the OSV advisory database and email the
admin when the findings change, and once a week while any remain. Thin
wrapper; the logic lives in backend/utils/dependency_check.py. Works only
on the production deployment with an alert address;
DEPENDENCY_CHECK_ENABLED=false turns it off.
"""
from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app
from backend.utils.dependency_check import check_and_report

logger = get_task_logger(__name__)


@celery.task(name='backend.tasks.dependency_check.check_dependencies')
def check_dependencies():
    """A part whose lookup failed (the Python packages or the web app's)
    is logged as a warning (a Sentry breadcrumb, not an event) and tried
    again on the next daily run, while the other part is reported as
    usual; after more than three days without a successful lookup of a
    part the admin gets an email, once a week. A failed email is logged
    by the mail helper at ERROR with its traceback (a Sentry event, with
    no package name) and sent again on the next daily run. The result
    holds counts only, no package names."""
    with flask_app.app_context():
        result = check_and_report(flask_app.config)
        if result.get("status") in ("lookup_failed", "email_failed"):
            logger.warning("Dependency check: %s", result)
        else:
            logger.info("Dependency check: %s", result)
        return result
