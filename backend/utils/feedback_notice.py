"""One email to the admin for each private feedback entry, without its text
(Peter, 2026-12-10: "the text never leaves Loore").

Every path that creates a UserFeedback row is covered the same way: a row
inserted in a session is remembered (id only), and when that session's
transaction commits, a background task sends one email per remembered row (the commit
never waits for the mail server). A rolled-back
transaction sends nothing. A failed email is logged and swallowed
(utils/email._send best_effort), so it never fails or undoes the feedback.

The email holds the time (UTC), the category (one of a fixed list), the
number of entries still "new", and a link to the Feedback tab. It never
decrypts and never names or describes the person.
"""
from sqlalchemy import event
from sqlalchemy.orm import Session

_KEY = "feedback_notice_ids"


def _remember(mapper, connection, target):
    from sqlalchemy.orm import object_session
    session = object_session(target)
    if session is not None:
        session.info.setdefault(_KEY, []).append(target.id)


def _forget(session, *args):
    # A savepoint rolling back is not the end of the transaction.
    if session.in_nested_transaction():
        return
    session.info.pop(_KEY, None)


def notify_ids(ids):
    """The count and the email, for the entries *ids*; run by the Celery
    task (tasks/feedback_notices) in its own session. Columns used:
    created_at, category, status. Not the text."""
    from backend.extensions import db
    from backend.models import UserFeedback as F
    from backend.utils.email import send_admin_feedback_notice
    rows = F.query.filter(F.id.in_(ids)).order_by(F.id).all()
    waiting = F.query.filter(F.status == "new").count()
    db.session.rollback()  # reads only; end the transaction
    for row in rows:
        send_admin_feedback_notice(row.created_at, row.category, waiting)


def _send_notices(session):
    # after_commit also fires when a savepoint is released: only the
    # outermost commit counts.
    if session.in_nested_transaction():
        return
    ids = session.info.pop(_KEY, None)
    if not ids:
        return
    # An id of an entry a savepoint undid stays in the list; the task
    # skips ids with no row, and a repeated id is sent once.
    ids = list(dict.fromkeys(ids))
    try:
        from backend.tasks.feedback_notices import notify_new_feedback
        notify_new_feedback.delay(ids)
    except Exception:
        # A broker problem never touches the commit.
        import logging
        logging.getLogger(__name__).exception(
            "The private feedback notice was not queued")


def install():
    from backend.models import UserFeedback
    event.listen(UserFeedback, "after_insert", _remember)
    event.listen(Session, "after_commit", _send_notices)
    event.listen(Session, "after_rollback", _forget)
