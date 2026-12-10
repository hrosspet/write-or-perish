"""One email to the admin for each private feedback entry, without its text
(Peter, 2026-12-10: "the text never leaves Loore").

Every path that creates a UserFeedback row is covered the same way: a row
inserted in a session is remembered (id only), and when that session's
transaction commits, one email goes out per remembered row. A rolled-back
transaction sends nothing. A failed email is logged and swallowed
(utils/email._send best_effort), so it never fails or undoes the feedback.

The email holds the time (UTC), the category (one of a fixed list), the
number of entries still "new", and a link to the Feedback tab. It never
decrypts and never names or describes the person.
"""
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

_KEY = "feedback_notice_ids"


def _remember(mapper, connection, target):
    from sqlalchemy.orm import object_session
    session = object_session(target)
    if session is not None:
        session.info.setdefault(_KEY, []).append(target.id)


def _forget(session, *args):
    session.info.pop(_KEY, None)


def _waiting_and_rows(session, ids):
    """Read through a connection of its own: a session cannot emit SQL in
    after_commit. Columns read: created_at, category, status. Not the text."""
    from backend.models import UserFeedback as F
    t = F.__table__
    with session.get_bind().connect() as conn:
        rows = conn.execute(
            select(t.c.id, t.c.created_at, t.c.category)
            .where(t.c.id.in_(ids)).order_by(t.c.id)).all()
        waiting = conn.execute(
            select(func.count()).select_from(t)
            .where(t.c.status == "new")).scalar() or 0
    return rows, waiting


def _send_notices(session):
    ids = session.info.pop(_KEY, None)
    if not ids:
        return
    try:
        from backend.utils.email import send_admin_feedback_notice
        rows, waiting = _waiting_and_rows(session, ids)
        for row in rows:
            send_admin_feedback_notice(row.created_at, row.category, waiting)
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "Failed to send the private feedback notice")


def install():
    from backend.models import UserFeedback
    event.listen(UserFeedback, "after_insert", _remember)
    event.listen(Session, "after_commit", _send_notices)
    event.listen(Session, "after_rollback", _forget)
