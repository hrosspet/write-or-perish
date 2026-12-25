"""The recordings an answer to something the person asked for is dictated
with (utils/fix_requests, docs/FIX-COPIES.md, "What people see").

The words go into the answer and to nobody before it is sent. Such a
recording carries a label with the request's number, so one that was never
sent comes back on that request's page, and never as the draft of an entry
or in Voice.
"""
from flask import current_app

from backend.extensions import db
from backend.models import Draft, FixRequest, NodeTranscriptChunk
from backend.utils.streaming_session import not_live_clause

_LABEL = "Answer "


def label_of(request_id):
    return f"{_LABEL}{request_id}"


def is_answer(label):
    return bool(label) and label.startswith(_LABEL)


def not_answer_clause():
    """Every Draft but the recordings of answers."""
    return db.or_(Draft.label.is_(None), Draft.label.notlike(f"{_LABEL}%"))


def may_record(user, label):
    """Whether *label* names something that *user* asked for."""
    if not is_answer(label) or not current_app.config.get("FIX_REQUESTS_V1"):
        return False
    number = label.removeprefix(_LABEL)
    return number.isdecimal() and len(number) < 10 and db.session.query(
        FixRequest.id).filter_by(
        id=int(number), user_id=user.id).first() is not None


def left(user_id, request_id):
    """What *user_id* dictated for an answer to this request and never sent,
    the newest first: its text is there or can still be made. None that
    somebody is recording now."""
    return Draft.query.filter(
        Draft.user_id == user_id, Draft.label == label_of(request_id),
        db.or_(Draft.content != "", db.and_(
            Draft.streaming_status.in_(("recording", "finalizing")),
            db.exists().where(
                NodeTranscriptChunk.session_id == Draft.session_id))),
        db.or_(Draft.streaming_status != "recording", not_live_clause()),
    ).order_by(Draft.updated_at.desc(), Draft.id.desc()).all()
