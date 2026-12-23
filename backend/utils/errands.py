"""Errands (A.240; docs/ERRANDS.md): the person hands Loore a piece of work
that belongs to an intention.

This module holds the errand itself: who may use it, what may be done with
it in which state, and what goes when its entries go."""
from flask import current_app

from backend.extensions import db
from backend.models import Errand
from backend.utils.hidden_rows import including_hidden_rows


def enabled_for(user):
    """Whether *user* has errands: the setting is on, and they are an
    admin, on its list, or it is on for everyone."""
    config = current_app.config
    if user is None or not config.get("ERRANDS_V1"):
        return False
    return bool(getattr(user, "is_admin", False)
                or config.get("ERRANDS_FOR_ALL")
                or user.id in (config.get("ERRANDS_USER_IDS") or ()))


# ── What goes when an entry goes ────────────────────────────────────────

def entries_gone(node_ids):
    """The entries *node_ids* lose their text for good now (the daily
    cleanup, the account purge). An errand goes with the entry where it was
    agreed: the note, the questions and answers, what was left out, the
    conversation with the provider and the result are one row. What it
    brought back goes with the entry that shows it. Returns how many
    errands were deleted. Nothing is decrypted; the caller commits."""
    ids = list(node_ids)
    if not ids:
        return 0
    with including_hidden_rows():
        # A repeat that stays doesn't point at a row that is gone. (The
        # foreign key does it too; SQLite only where it is switched on.)
        going = db.session.query(Errand.id).filter(Errand.node_id.in_(ids))
        Errand.query.filter(Errand.again_of.in_(going)).update(
            {Errand.again_of: None}, synchronize_session=False)
        gone = Errand.query.filter(Errand.node_id.in_(ids)).delete(
            synchronize_session=False)
        Errand.query.filter(Errand.result_node_id.in_(ids)).update(
            {Errand.result_node_id: None, Errand.result: None,
             Errand.trail: None, Errand.work: None},
            synchronize_session=False)
        for column in (Errand.meaning_node_id, Errand.offer_node_id):
            Errand.query.filter(column.in_(ids)).update(
                {column: None}, synchronize_session=False)
    return gone


def stop_all(user_id, rows=None, dry_run=False):
    """End the errands of an account whose data is being deleted (*rows*: a
    condition, when only some of them go): a worker
    asks for the state before each request and while a stream runs, so it
    sends nothing more. Returns how many were at work."""
    with including_hidden_rows():
        at_work = Errand.query.filter(Errand.user_id == user_id,
                                      Errand.state.in_(Errand.AT_WORK))
        if rows is not None:
            at_work = at_work.filter(rows)
        if dry_run:
            return at_work.count()
        return at_work.update(
            {Errand.state: "stopped", Errand.step: None, Errand.work: None},
            synchronize_session=False)
