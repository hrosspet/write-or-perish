"""Live conversation in the first reflection, before the free period starts
(docs/LIVE-CALL.md, "The first reflection"; the reflection's own limit is
utils/free_period's).

The limit keeps its numbers. What a person says from Record to Stop is ONE
of their turns, however many short entries it becomes: entries name the
conversation they were said in (Node.started_from, live_call.call_mark), so
the count does not depend on Stop being pressed, on the page, or on Redis.
A conversation has one usual reply (to Stop), and a recording is the rest of
the one conversation it began with (live_call.link_recording), once.
All live conversations together last at most LIVE_MINUTES, from each one's
start to its last request, counted from the account's own cost rows: the
page says nothing about it, and two windows at once count twice.

What happens at a limit in the middle of a conversation is told with the
turn that reaches it (``then``), so nothing is cut:

- "record": the live time is used up, turns are left. Loore answers, and
  the page goes on recording as without live: the answer comes at Stop.
- "close": this is the last answer of the reflection. It has the closing
  words the limit always has, and the conversation ends with it.
"""
from datetime import datetime

from flask import current_app
from sqlalchemy import func

from backend.extensions import db
from backend.models import APICostLog, Node
from backend.utils import free_period as fp
from backend.utils.live_call import (
    ENTRY_MARK, _transcription_row, call_mark, call_of_reply, cost_ref,
    read_call)

# INTRODUCED CONSTANT (Peter is asked about it): the minutes of live
# conversation before the start, altogether. Setting
# FIRST_REFLECTION_LIVE_MINUTES.
LIVE_MINUTES = 20

# INTRODUCED HEURISTICS that bound what one account can use before the
# start, whatever a client sends. Nobody meets them by talking
# (frontend/src/call/simulation.limits.test.js holds lively conversations
# against them).
# Live turns are taken this long after the live time was used up: the last
# answer, and going on before it begins.
GRACE_SECONDS = 3 * 60
# How often the entry the live time ended with is gone on with.
AGAIN_AFTER = 8
# Loore's live answers in all, those that were taken back after the model
# had begun included. Shortly before, the conversation goes on as a
# recording, so that the answer to Stop is always left.
MAX_ANSWERS = 400
ANSWERS_LEFT = 2 * AGAIN_AFTER

LIVE_OVER_CODE = "live_time_used"
LIVE_OVER_TEXT = ("The live conversation before your free period starts has "
                  "reached its length. You can go on recording.")

# The turn's note when the conversation goes on as a recording.
THEN_RECORD_NOTE = (
    "[After this answer they go on speaking, but you hear them only when "
    "they press Stop, and answer then. Answer what they said, and end with "
    "one short sentence that tells them so.]")


def limit_seconds():
    return 60 * int(current_app.config.get("FIRST_REFLECTION_LIVE_MINUTES")
                    or LIVE_MINUTES)


def bound_to(user):
    """The only thread a call of *user* may write in: the first
    reflection's, before the start. None after it."""
    if not fp.before_start(user):
        return None
    refl = fp.first_reflection(user)
    return refl.root_id if refl is not None else None


def note_start(call):
    """A row for the start of a call before the start of the period: its
    length is counted from it. Commits."""
    if call.root is not None:
        _transcription_row(call, 0)
        db.session.commit()


def used_seconds(user, refl, call=None, now=None):
    """How long the account's live conversations have lasted since its
    invitation was accepted; *call*, the one going on, until now."""
    now = now or datetime.utcnow()
    query = db.session.query(
        APICostLog.request_ref, func.min(APICostLog.created_at),
        func.max(APICostLog.created_at)).filter(
        APICostLog.user_id == user.id,
        APICostLog.request_type == "transcription",
        APICostLog.request_ref.like("call:%"))
    since = getattr(refl.record, "claimed_at", None)
    if since is not None:
        query = query.filter(APICostLog.created_at >= since)
    mine = cost_ref(call) if call is not None else None
    seconds = sum((last - first).total_seconds() for ref, first, last
                  in query.group_by(APICostLog.request_ref) if ref != mine)
    if call is not None:
        seconds += max(0.0, (now - call.started).total_seconds())
    return seconds


def time_left(user, refl, call=None):
    return used_seconds(user, refl, call) < limit_seconds()


def is_overdue(user, call):
    """A bound call that goes on after the live time and its grace, by the
    account's own rows: Redis is not asked."""
    if not fp.before_start(user):
        return False
    refl = fp.first_reflection(user)
    return refl is None or (used_seconds(user, refl, call)
                            > limit_seconds() + GRACE_SECONDS)


def _is_live(row):
    return (row.started_from or "").startswith(ENTRY_MARK)


def answers(user, refl, rows, reply_id=None):
    """Loore's live answers before the start (*reply_id* not counted): the
    replies there are under what was said live, and those that are gone
    again (taken back, or "[listening]") but whose model call was paid.
    The rows of the latter are purged; the cost rows name them, and nothing
    else of the account's can be deleted before the start."""
    said = {r.id for r in rows if _is_live(r)}
    there = {r.id for r in rows if r.deleted_at is None}
    replies = {r.id for r in rows if r.node_type == "llm"
               and r.parent_id in said and r.id in there}
    query = db.session.query(APICostLog.request_ref).filter(
        APICostLog.user_id == user.id, APICostLog.cost_microdollars > 0,
        APICostLog.request_ref.like("node:%"))
    since = getattr(refl.record, "claimed_at", None)
    if since is not None:
        query = query.filter(APICostLog.created_at >= since)
    paid = {int(ref[5:]) for (ref,) in query.distinct()
            if ref[5:].isdigit()}
    return len((replies | (paid - there)) - {reply_id})


def answer_allowed(user, refl, rows, parent_id, reply_id=None):
    """Whether something said live may get (another) reply: not past
    MAX_ANSWERS, and none in a conversation that had the usual reply to its
    Stop, which closes it."""
    by_id = {r.id: r for r in rows}
    said = by_id.get(parent_id)
    said = fp._chain_head(said, by_id) if said is not None else None
    if said is None or not _is_live(said):
        return True
    same = {r.id for r in rows if r.started_from == said.started_from}
    parts = {r.id for r in rows if fp._chain_head(r, by_id).id in same}
    under = [r.id for r in rows if r.node_type == "llm"
             and r.parent_id in parts and r.deleted_at is None
             and r.llm_task_status not in fp._FAILED and r.id != reply_id]
    if under and any(call_of_reply(node) is None for node in
                     Node.query.filter(Node.id.in_(under))):
        return False
    return answers(user, refl, rows, reply_id) < MAX_ANSWERS


def has_entry(call):
    """Whether *call* has an entry already: then it is one of the counted
    turns, and may go on."""
    return db.session.query(Node.id).filter(
        Node.user_id == call.user_id, Node.node_type == "user",
        Node.started_from == call_mark(call)).first() is not None


def after_this_answer(user, call, entry):
    """What follows the answer to *entry* (just written): None, "record" or
    "close" (above)."""
    if call.root is None or not fp.before_start(user):
        return None
    refl = fp.first_reflection(user)
    if refl is None:
        return None
    usage = fp.reflection_usage(user, refl)
    if (usage.audio_seconds >= usage.audio_limit
            or fp.conversation_tokens(entry)
            >= fp.caps_config().conversation):
        return "close"
    if time_left(user, refl, call) and answers(
            user, refl, fp._rows_of(user, refl)) < MAX_ANSWERS - ANSWERS_LEFT:
        return None
    return "close" if usage.turns >= usage.turn_limit else "record"


def note_for(then):
    """The note of a live answer after which something changes, or None.
    Not the counting notes of the usual replies: the whole conversation is
    one turn."""
    return {"close": fp.LIMIT_NOTE_LAST, "record": THEN_RECORD_NOTE}.get(then)


# ── The gate (free_period.refuse_before_start) ───────────────────────────

def classify(user, refl, method, path, body, form, inside):
    """What the gate makes of a request to /api/call: ("closed", None) for
    one that is not about the first reflection's thread, else ("open",
    None) or the kind of check it needs, with the call it names."""
    closed = ("closed", None)
    rest = path[len("/api/call/"):]
    parts = rest.split("/")
    if method == "GET" and parts[0] == "reply" and len(parts) == 2:
        return ("open", None) if _reply_of(user, parts[1], inside) else closed
    if method != "POST":
        return closed
    if rest == "stop":
        return (("open", None) if _reply_of(user, body.get("reply_id"),
                                            inside) else closed)
    if rest == "start":
        return (("call_start", None) if inside(body.get("node_id"))
                else closed)
    # Everything else names its call, which was signed for this thread.
    is_audio = parts[0] == "entry" and len(parts) == 3 and parts[2] == "audio"
    call = read_call((form if is_audio else body).get("call_id"), user.id)
    if call is None or call.root != refl.root_id:
        return closed
    if is_audio:
        return ("call_audio", call) if inside(parts[1]) else closed
    named = [body.get(k) for k in ("parent_id", "replaces")
             if body.get(k) is not None]
    if not all(inside(node_id) for node_id in named):
        return closed
    if rest == "secret":
        return "call_secret", call
    if rest in ("turn", "end"):
        return ("call_write", call) if named else closed
    if rest == "recording":
        return ("open", None) if named else closed
    return closed


def _reply_of(user, reply_id, inside):
    """A reply in the thread, or one of a call's that is gone already (its
    stream then says why)."""
    from backend.utils.live_call import outcome_of
    try:
        reply_id = int(reply_id)
    except (TypeError, ValueError):
        return False
    return inside(reply_id) or outcome_of(reply_id, user.id) is not None


def refuse(user, refl, kind, call, body, transcribe=False):
    """The answer to a request of *kind* that is over a limit, or None."""
    from flask import jsonify
    if kind == "call_audio":
        # The entry's own recording is always taken; its words only while
        # there is recorded time, as a recording's chunks are.
        if not transcribe or fp._audio_left(user, refl):
            return None
        return jsonify({"error": fp.AUDIO_LIMIT_TEXT,
                        "code": "recording_too_large",
                        "reason": fp.LIMIT_REASON}), 400
    limit = fp.not_started_response(fp.LIMIT_REASON, fp.LIMIT_MESSAGE)
    if kind == "call_start" or (kind == "call_write" and not has_entry(call)):
        allowed = fp.write_allowed(user, refl)
        if not allowed or refl.wrote:
            db.session.commit()
        if not allowed:
            return limit
    if kind == "call_write":
        # As at a recording's start: the conversation has room before it.
        from backend.utils.live_call_closing import remembered_place
        place = remembered_place(
            body.get("replaces") or body.get("parent_id"), user.id)
        return None if fp._conversation_room(user, place, None) else limit
    if not time_left(user, refl, call):
        return jsonify({"error": LIVE_OVER_TEXT, "code": LIVE_OVER_CODE}), 429
    return None
