"""A live voice call with Loore (docs/LIVE-CALL.md, #153), behind
LIVE_CALL_V1. The rules are in utils/live_call*.py; here is what a
request may do: every id in it is checked against the signed-in person,
and against the call its token names."""
import re
import time
from datetime import datetime
from functools import wraps

from flask import Blueprint, Response, current_app, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import Node
from backend.utils import call_recording, open_streams, voice_timing
from backend.utils.audio_storage import is_storage_id
from backend.utils.live_call import (
    CallBusy, CallState, SecretRefused, SecretUnavailable, alive_place,
    call_reported, charge_transcription, claim_recording, hint_languages,
    is_call_reply,
    link_recording, linked_entry, live_call_allowed, new_call, new_secret,
    one_at_a_time, outcome_of, quiet_update, read_call, reply_nodes,
    stop_reply, was_said,
)
from backend.utils.live_call_closing import (
    below_closing, closing_fields, closing_under, has_tools, is_closing,
    is_leaf, remember_closing, remembered_place,
)
from backend.utils.live_call_stream import reply_events
from backend.utils.live_call_turns import (
    WAITING_FOR_RECORDING, call_entry, expect_recording, go_on_with,
    new_entry, recorded_before, recording_expected, refusal, reply_under,
    start_reply, take_recording,
)
from backend.utils.request_size import (
    DEFAULT_MAX_BODY_BYTES, UPLOAD_MAX_BODY_BYTES, body_limit,
)
from backend.utils.spend import require_spend_headroom

call_bp = Blueprint("call", __name__)

_KEY_RE = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
# How long POST /entry/<id>/audio?transcribe=1 waits for the transcript of
# an entry (usually a few seconds; the proxy gives a request 60).
TRANSCRIPT_WAIT_SECONDS = 50

# INTRODUCED CONSTANT: the characters one turn may bring, an entry's cap
# (utils/node_split.NODE_CHAR_CAP), close to two hours of speech. Voice and
# Text mode have no limit of their own beside the size of a request (2 MB).
MAX_TURN_CHARS = 100_000

CALL_OVER = ({"error": "This call is over. Start a new one.",
              "code": "call_over"}, 404)
NOT_FOUND = ({"error": "Not found", "code": "not_found"}, 404)
BUSY = ({"error": "Loore is still saving what you said before. "
                  "Please try again.", "code": "call_busy"}, 503)
LIVE_OVER = ({"error": "The live conversation is over. You can go on "
                       "recording.", "code": "live_over"}, 409)
TOO_LONG = ({"error": "This is too long for one turn.",
             "code": "text_too_long"}, 413)
NO_SECRET = ({"error": "Loore can't listen right now. Please try again in "
                       "a moment.", "code": "transcription_unavailable"},
             503)


def _too_many_secrets(wait):
    minutes = max(1, -(-wait // 60))
    return {"error": "Too many calls were started in the last hour. You can "
                     f"call again in {minutes} "
                     f"minute{'' if minutes == 1 else 's'}.",
            "code": "too_many_secrets", "retry_after": wait}, 429


def callers_only(view):
    """404 for everyone who does not have live calls (LIVE_CALL_V1 off,
    or on for others only), as for a route that does not exist."""
    @wraps(view)
    def gated(*args, **kwargs):
        if not live_call_allowed(current_user):
            return _say(NOT_FOUND)
        return view(*args, **kwargs)
    return gated


def _say(answer):
    body, status = answer
    return jsonify(body), status


def _json():
    """The request's JSON object, whatever content type it came with (a
    page that closes sends it as a beacon); {} without one."""
    data = request.get_json(force=True, silent=True)
    return data if isinstance(data, dict) else {}


def _id(value):
    """A node id as sent, None for none; raises ValueError for anything
    else."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("not an id")
    return value


def _call(data):
    return read_call(data.get("call_id"), current_user.id)


def _in_its_thread(call, node):
    """Whether *node* (or none) may be named in *call*: any of the
    person's, or, for a call bound to one thread (before the start of a
    free period), only one of that thread."""
    if call.root is None:
        return True
    from backend.utils.thread_tree import thread_root_of
    return (node is not None
            and thread_root_of([node.id]).get(node.id) == call.root)


def _session(data):
    """The id of the recording that runs along, as the page names it, or
    None."""
    session = data.get("session")
    return session if isinstance(session, str) and is_storage_id(
        session) else None


def _user():
    return current_user._get_current_object()


@call_bp.route("/start", methods=["POST"])
@login_required
@callers_only
@require_spend_headroom
def start():
    """Whether the person may call here, and what the page needs to begin:
    ``{call_id, parent_id, transcription: {value, expires_at, url,
    model}}``. The refusals of a Voice recording's start, with the same
    codes. No node is made.

    ``have_secret`` true: the page still holds a good secret from a start a
    few minutes ago; ``transcription`` is null then, and none is counted.
    ``secret_of``: the call it came with. Another account's (a tab that stayed
    open while somebody else signed in): this one gets its own."""
    data = _json()
    try:
        node_id = _id(data.get("node_id"))
    except ValueError:
        return _say(NOT_FOUND)
    user, parent = _user(), None
    if node_id is not None:
        node_id = remembered_place(node_id, user.id)
        node = db.session.get(Node, node_id)
        if node is None or node.human_owner_id != user.id:
            return _say(NOT_FOUND)
        if node.deleted_at is not None:
            return jsonify({"error": "This entry was deleted.",
                            "code": "entry_deleted"}), 410
        parent = below_closing(alive_place(node_id, user.id)[0], user.id)
    refused = refusal(user, parent)
    if refused is not None:
        return _say(refused)
    # The count of recordings and starts, as at a recording's start; the
    # call holds no recording open, so the account's lock goes at once.
    from backend.utils.recording_limits import recording_start_refusal
    refused = recording_start_refusal(user.id, new=True, usage=True)
    db.session.rollback()
    if refused is not None:
        return refused
    parent_id = parent.id if parent is not None else None
    from backend.utils import reflection_live
    call, token = new_call(user.id, root=reflection_live.bound_to(user))
    given = None
    if data.get("have_secret") is not True or (
            "secret_of" in data
            and read_call(data["secret_of"], user.id) is None):
        given, refused = _secret(call)
        if refused is not None:
            return _say(refused)
    reflection_live.note_start(call)
    _warm(call, user, parent_id)
    return jsonify({"call_id": token, "parent_id": parent_id,
                    "transcription": given})


def _secret(call):
    """(a transcription secret for *call*, None), or (None, answer)."""
    try:
        with one_at_a_time(call.user_id):
            return new_secret(
                call, hint_languages(request.accept_languages.values())), None
    except SecretRefused as e:
        return None, _too_many_secrets(e.wait)
    except SecretUnavailable:
        return None, NO_SECRET
    except CallBusy:
        return None, BUSY


def _warm(call, user, parent_id):
    """Have the call's prompt in the provider's cache before the first
    words end (Anthropic only, as for a recording). Never in the way of
    the call."""
    try:
        from backend.tasks.llm_completion import prewarm_live_call
        prewarm_live_call.delay(user.id, call.started.isoformat(), parent_id)
    except Exception as e:  # noqa: BLE001 - the first turn is slower
        current_app.logger.warning(
            "Live call: no warm-up (%s)", type(e).__name__)


@call_bp.route("/secret", methods=["POST"])
@login_required
@callers_only
@require_spend_headroom
def secret():
    """A fresh transcription secret for a call that goes on."""
    call = _call(_json())
    if call is None:
        return _say(CALL_OVER)
    # AI usage set to None since the call began: nothing more is heard.
    from backend.utils.llm_nodes import (
        ai_usage_refused_response, voice_turn_refusal)
    refused = voice_turn_refusal(_user())
    if refused is not None:
        return ai_usage_refused_response(refused)
    given, refused = _secret(call)
    return _say(refused or (given, 200))


@call_bp.route("/turn", methods=["POST"])
@login_required
@callers_only
def turn():
    """The entry and the start of its reply: ``{entry_id, reply_id}``.

    ``final`` true: the person pressed Stop; sent at every Stop, also when
    nothing is unanswered (``text`` empty then). This one request saves what
    was said and starts the reply to Stop; the call takes no other turn after
    it. The answer says which one with ``closing``:

    - true: Loore has answered in this call. The reflection is done for the
      person, and Loore makes its closing turn (utils/live_call_closing): the
      page shows Record again, plays its words when they come (``aloud``),
      and goes on under ``reply_id``. ``reply_id`` null: it is left out
      (``code`` says why, e.g. the usage limit), which is no error.
    - false: the usual Voice reply to all of it (usual effort, every tool,
      proposals), which the page follows as the one after a recording; or,
      with ``reply_id`` null, there is nothing to do.

    ``after`` names the key of a turn whose answer the page had not seen yet:
    this one goes on with that turn's entry. ``promised``: Loore said it would
    prepare a change at Stop.

    ``session``: the recording that runs along (utils/call_recording). It
    belongs to this entry from now on; with ``final`` it is over.
    ``entry`` "glean": a new thread is started from the Glean card.

    A refusal (402, 403, 409, 429) keeps what was said: its body carries
    ``entry_id`` beside the usual ``error`` and ``code``, and ``reply_id``
    null. With ``recording`` true the words come from the entry's
    recording (POST /entry/<id>/audio?transcribe=1), and the reply starts
    there: ``reply_id`` is null."""
    received = time.time()
    data = _json()
    call = _call(data)
    if call is None:
        return _say(CALL_OVER)
    return _once(call, data, lambda state, key: _turn(
        call, state, key, data, received))


def _once(call, data, act):
    """Carry out *act* one at a time per account, and answer a repeated
    request (the same ``key``) with the first one's answer."""
    key = data.get("key")
    if key is not None and not (
            isinstance(key, str) and _KEY_RE.fullmatch(key)):
        return jsonify({"error": "Invalid key", "code": "invalid"}), 400
    state = CallState(call)
    try:
        with one_at_a_time(call.user_id):
            answer = state.answer(key)
            if answer is None:
                answer = act(state, key)
                state.remember_answer(key, *answer)
            return _say(answer)
    except CallBusy:
        return _say(BUSY)


def _turn(call, state, key, data, received):
    user = _user()
    text = data.get("text")
    text = text.strip() if isinstance(text, str) else ""
    recording = data.get("recording") is True
    final = data.get("final") is True
    promised = (final and data.get("promised") is True
                and _has_tools(data.get("parent_id")))
    if len(text) > MAX_TURN_CHARS:
        return TOO_LONG
    if not text and not recording and not final:
        return {"error": "There are no words in this turn.",
                "code": "empty"}, 400
    ended = state.get("final")
    if ended and not (final and key and ended == key):
        # Stop was answered, or is being: only that request may come again.
        # (A turn that was still on its way: its words came with that one.)
        return CALL_OVER
    try:
        parent_id, replaces = _id(data.get("parent_id")), _id(
            data.get("replaces"))
    except ValueError:
        return NOT_FOUND
    session = _session(data)
    # The same request once more after its entry was written: that entry.
    written = state.get(f"e:{key}") if key else None
    if (session is not None and not written
            and not claim_recording(session, call)):
        # The page has given Stop to the recording meanwhile: that writes
        # these words down, and answers them.
        return CALL_OVER
    if final:
        state.put(final=key or "-")
        if replaces is None and isinstance(data.get("after"), str):
            earlier = state.get(f"e:{data['after']}")
            replaces = int(earlier) if earlier else None
    elif not _goes_on(call, state, user, replaces):
        return LIVE_OVER
    if not text and not recording:
        return _stop_without_words(call, state, user, data, parent_id,
                                   session, promised)
    entry = call_entry(int(written), call) if written else None
    if entry is not None and not recording:
        # And its reply, when only the note of it is missing.
        started = reply_under(entry, call, final)
        if started is not None:
            state.put(entry=entry.id, reply=started)
            return {"entry_id": entry.id, "reply_id": started,
                    **(_which(started) if final else {})}, 200
    if entry is None:
        entry, refused = _write(
            call, user, text or WAITING_FOR_RECORDING, parent_id, replaces,
            data.get("seconds"), len(text), recording, data.get("entry"))
        if refused is not None:
            return refused
        state.put(entry=entry.id, reply=None,
                  **({f"e:{key}": entry.id} if key else {}))
    entry_id = entry.id
    if session is not None:
        link_recording(session, call, entry_id)
    if recording:
        expect_recording(state, entry_id)
        return {"entry_id": entry_id, "reply_id": None}, 200
    marks = {"turn_received": received}
    if final:
        return _final_reply(call, state, user, entry, session, marks,
                            promised)
    return _reply(call, state, user, entry, data.get("silent") is True, marks)


def _has_tools(node_id):
    """live_call_closing.has_tools for a node id as sent."""
    try:
        return has_tools(_id(node_id), current_user.id)
    except ValueError:
        return False


def _goes_on(call, state, user, replaces):
    """Whether a live turn is still taken. Before the start of a free
    period the live time ends (utils/reflection_live): the entry it ended
    with may be gone on with a few times, and nothing after it. A call's
    final turn is not asked: there is one, so it is the one entry more."""
    from backend.utils import reflection_live
    if call.root is None:
        return True
    if reflection_live.is_overdue(user, call):
        return False
    last = state.get("then")
    if not last:
        return True
    again = int(state.get("again") or 0) + 1
    state.put(again=again)
    return last == str(replaces) and again <= reflection_live.AGAIN_AFTER


def _which(reply_id):
    """live_call_closing.closing_fields of the reply to Stop."""
    return closing_fields(db.session.get(Node, reply_id))


def _final_reply(call, state, user, entry, session=None, marks=None,
                 promised=False):
    """The reply to Stop: the closing turn when Loore has answered in this
    call, else the usual Voice reply. The recording that ran along is over
    with it, also when there can be no reply: what was said is in the
    thread."""
    entry_id = entry.id
    closing = is_closing(call, entry)
    body, status = _reply(call, state, user, entry, False,
                          None if closing else marks, final=True,
                          promised=promised, closing=closing)
    body, status = _as_final(state, body, status, closing, entry_id,
                             promised)
    _recording_over(session, user, entry_id, body)
    return body, status


def _as_final(state, body, status, closing, place_id, promised):
    """The answer to Stop. A closing turn that is refused (the usage limit,
    a change that waits for approval, a thread that is too long) is left
    out: the person is done, and what they said is saved. But when Loore has
    *promised* them a change, they are told, as of any refused reply."""
    if not closing or promised and status != 200:
        return {**body, "closing": False}, status
    remember_closing(
        state, body.get("reply_id") if status == 200 else None, place_id)
    if status == 200:
        return {**body, **_which(body["reply_id"])}, status
    return {"entry_id": body.get("entry_id"), "reply_id": None,
            "closing": True,
            "code": body.get("code") or body.get("error")}, 200


def _recording_over(session, user, entry_id, body):
    """Stop was answered: the recording *session* is over. (One that the
    page has finalized meanwhile finds the answer itself:
    call_recording.end_with_stop.)"""
    draft = (call_recording.own_recording(session, user.id)
             if session is not None else None)
    if draft is not None:
        call_recording.end(draft, entry_id, body)


def _stop_without_words(call, state, user, data, parent_id, session,
                        promised):
    """Stop, with nothing new said: the closing turn under Loore's last
    answer. When there is none (no answer in this call yet, or a first
    reflection, where Loore has no tools), nothing is made and the call is
    over; but a change it *promised* is prepared in any case."""
    charge_transcription(call, data.get("seconds"))
    db.session.commit()
    place, known = (alive_place(parent_id, user.id)
                    if parent_id is not None else (None, False))
    if not known or place is None or not _in_its_thread(call, place):
        if promised or parent_id is not None and not known:
            return NOT_FOUND
        place = None
    if place is not None:
        there = closing_under(place, call)
        started = (there.id if there is not None
                   else reply_under(place, call, final=True) if promised
                   else None)
        if started is not None:
            body = {"entry_id": None, "reply_id": started, **_which(started)}
            _recording_over(session, user, None, body)
            return body, 200
    closing = (place is not None and _has_tools(place.id)
               and is_closing(call, place))
    # Written under in another window meanwhile: the conversation goes on
    # there, and Loore's next turn knows all of it.
    if not promised and not (closing and is_leaf(place)):
        return _nothing_to_do(state, user, session)
    reply_id, refused = start_reply(call, user, place, final=True,
                                    promised=promised, closing=closing)
    body, status = (({**refused[0], "reply_id": None}, refused[1])
                    if refused is not None
                    else ({"reply_id": reply_id}, 200))
    body, status = _as_final(state, {**body, "entry_id": None}, status,
                             closing, place.id if place is not None else None,
                             promised)
    _recording_over(session, user, None, body)
    return body, status


def _nothing_to_do(state, user, session):
    draft = (call_recording.own_recording(session, user.id)
             if session is not None else None)
    if draft is not None:
        _nothing_unsent(state, draft, user)
    return {"entry_id": None, "reply_id": None, "closing": False}, 200


def _write(call, user, text, parent_id, replaces, seconds, chars,
           recording=False, card=None):
    """Save *text* as the turn's entry and commit: (entry, None), or
    (None, answer) for an id that is not the person's."""
    earlier = 0
    if replaces is not None:
        entry = call_entry(replaces, call)
        if entry is not None and not _in_its_thread(call, entry):
            return None, NOT_FOUND
        if entry is None:
            gone = db.session.get(Node, replaces)
            if (gone is None or gone.user_id != user.id
                    or gone.node_type != "user" or gone.deleted_at is None):
                return None, NOT_FOUND
            # Deleted in another window meanwhile: a new entry.
            parent = (alive_place(gone.parent_id, user.id)[0]
                      if gone.parent_id else None)
            if not _in_its_thread(call, parent):
                return None, NOT_FOUND
            entry = new_entry(call, user, text, parent)
        else:
            entry, earlier = go_on_with(entry, call, user, text, recording)
    else:
        parent = None
        if parent_id is not None:
            parent, known = alive_place(parent_id, user.id)
            if not known:
                return None, NOT_FOUND
        if not _in_its_thread(call, parent):
            return None, NOT_FOUND
        entry = new_entry(call, user, text, parent, card)
    charge_transcription(call, seconds, chars - earlier)
    db.session.commit()
    return entry, None


def _reply(call, state, user, entry, silent, marks=None, final=False,
           promised=False, closing=False):
    from backend.utils import reflection_live
    entry_id = entry.id
    # Before the start of a free period: what follows this answer
    # (reflection_live: "record", "close"), or None.
    then = None if final else reflection_live.after_this_answer(
        user, call, entry)
    reply_id, refused = start_reply(call, user, entry, silent, marks, final,
                                    promised, then,
                                    **({"closing": True} if closing else {}))
    if refused is not None:
        body, status = refused
        return {**body, "entry_id": entry_id, "reply_id": None}, status
    state.put(entry=entry_id, reply=reply_id,
              **({"then": entry_id} if then else {}))
    return {"entry_id": entry_id, "reply_id": reply_id,
            **({"then": then} if then else {})}, 200


@call_bp.route("/reply/<int:reply_id>", methods=["GET"])
@login_required
@callers_only
def reply(reply_id):
    """The reply as it is written and spoken, as server-sent events
    (utils/live_call_stream). ``?after=<index>``, or the Last-Event-ID a
    browser sends when it connects again: the last part it has."""
    if (not is_call_reply(db.session.get(Node, reply_id), current_user.id)
            and outcome_of(reply_id, current_user.id) is None):
        return _say(NOT_FOUND)
    after = request.headers.get("Last-Event-ID") or request.args.get("after")
    after = int(after) if after and after.isdigit() else -1
    slot = open_streams.admit(current_user.id)
    if slot is None:
        return open_streams.too_many_response()
    events = reply_events(current_app._get_current_object(), reply_id,
                          current_user.id, after)
    db.session.rollback()
    return Response(
        open_streams.CountedStream(events, slot),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"})


@call_bp.route("/timing", methods=["GET"])
@login_required
@callers_only
def timing():
    """Where the time of the person's own last turns in calls went:
    ``{turns: [{node_id, marks, facts, stages}], medians}``, newest first
    (utils/voice_timing.CALL_STAGES). Times only."""
    turns = voice_timing.recent_call_turns(current_user.id)
    return jsonify({"turns": turns, "medians": voice_timing.medians(
        turns, voice_timing.CALL_STAGES)})


@call_bp.route("/stop", methods=["POST"])
@login_required
@callers_only
def stop():
    """The person spoke over the reply: ``{parent_id}``, where their next
    entry goes (null: the reply is gone and so is what it answered).
    ``ended``: it was not their voice that stopped it, but Stop, a page
    that was left, or live giving way to the recording."""
    data = _json()
    try:
        reply_id = _id(data.get("reply_id"))
    except ValueError:
        reply_id = None
    heard = data.get("heard")
    if (isinstance(heard, bool) or not isinstance(heard, (int, float))
            or not 0 <= heard < 10_000_000):
        heard = 0
    if reply_id is None:
        return _say(NOT_FOUND)
    if outcome_of(reply_id, current_user.id) is None and not is_call_reply(
            db.session.get(Node, reply_id), current_user.id):
        return _say(NOT_FOUND)
    try:
        with one_at_a_time(current_user.id):
            tip = stop_reply(reply_id, current_user.id, int(heard),
                             ended=data.get("ended") is True)
    except CallBusy:
        return _say(BUSY)
    return jsonify({"parent_id": tip})


@call_bp.route("/recording", methods=["POST"])
@login_required
@callers_only
def recording():
    """What the running recording ``session`` holds from before its chunk
    ``before`` is in the thread, with its own sound (entry ``entry_id``),
    and answered: it is let go of there. What follows belongs under
    ``parent_id``: ``{parent_id}``, the place found for it."""
    data = _json()
    call, session = _call(data), _session(data)
    if call is None:
        return _say(CALL_OVER)
    before = data.get("before")
    try:
        entry_id, parent_id = _id(data.get("entry_id")), _id(
            data.get("parent_id"))
    except ValueError:
        return _say(NOT_FOUND)
    draft = (call_recording.own_recording(session, current_user.id)
             if session else None)
    if (draft is None or isinstance(before, bool)
            or not isinstance(before, int)
            or not 0 <= before <= call_recording.MAX_CHUNKS):
        return _say(NOT_FOUND)
    place = (alive_place(parent_id, current_user.id)[0]
             if parent_id is not None else None)
    if parent_id is not None and not _in_its_thread(call, place):
        return _say(NOT_FOUND)
    parent_id = place.id if place is not None else None
    call_recording.let_go(draft, before, parent_id)
    # Not when the next entry has been sent meanwhile: it is that one's now.
    linked = linked_entry(session, current_user.id)
    if linked is not None and linked[1] == entry_id:
        link_recording(session, call, None)
    return jsonify({"parent_id": parent_id})


@call_bp.route("/entry/<int:entry_id>/audio", methods=["POST"])
@body_limit(DEFAULT_MAX_BODY_BYTES, form=UPLOAD_MAX_BODY_BYTES)
@login_required
@callers_only
def entry_audio(entry_id):
    """The entry's recording (multipart: ``audio_file``, ``call_id``).

    ``?transcribe=1``: its words come from this recording. The answer
    waits for them (up to TRANSCRIPT_WAIT_SECONDS) and starts the reply,
    unless the form says ``reply=0`` (the call has ended):
    ``{entry_id, reply_id, text}``. 202 with ``reply_id`` null when the
    transcript takes longer; it still reaches the entry.

    When the person went on with an entry whose words came from its
    recording, the entry's recording comes again, from its beginning: it
    replaces the first, and its words are joined with what the entry says
    (live_call.heard_words)."""
    deadline = time.monotonic() + TRANSCRIPT_WAIT_SECONDS
    call = _call(request.form)
    if call is None:
        return _say(CALL_OVER)
    entry = call_entry(entry_id, call)
    if entry is None:
        return _say(NOT_FOUND)
    from backend.routes.nodes import (
        MAX_AUDIO_BYTES, _allowed_file, _save_audio_file)
    file = request.files.get("audio_file")
    if file is None or not file.filename:
        return jsonify({"error": "Field 'audio_file' is required"}), 400
    if not _allowed_file(file.filename):
        return jsonify({"error": "Unsupported file type"}), 415
    if (request.content_length or 0) > MAX_AUDIO_BYTES:
        return jsonify({"error": "File too large"}), 413
    transcribe = request.args.get("transcribe") == "1"
    if (transcribe and entry.transcription_status is not None
            and not recording_expected(CallState(call), entry_id)):
        # The same request once more: its transcript is on its way, or here.
        return _with_transcript(call, entry_id, deadline)
    from backend.utils.recording_limits import finalized_upload_seconds
    seconds = []
    url = _save_audio_file(
        file, current_user.id, entry_id, "original",
        before_encrypt=lambda path: seconds.append(
            finalized_upload_seconds(path)))
    # Kept whatever comes of its words.
    quiet_update(entry_id, audio_original_url=url,
                 audio_mime_type=file.mimetype)
    db.session.commit()
    call_reported(call)
    call_recording.entry_has_sound(call, entry_id)
    if not transcribe:
        return jsonify({"entry_id": entry_id})
    refused = _transcribe(call, entry_id, url, file, seconds[0], deadline)
    if refused is not None:
        return refused
    return _with_transcript(call, entry_id, deadline)


def _transcribe(call, entry_id, url, file, seconds, deadline):
    """Queue the entry's recording for the usual transcription, by the
    rules of a recording's end: also for an account that reached its limit
    meanwhile (live_call_turns.take_recording), not where AI may not read.
    None, or an answer when it is kept without its words."""
    from backend.routes.nodes import AUDIO_STORAGE_ROOT
    from backend.tasks.transcription import transcribe_audio
    from backend.utils.recording_ai_usage import (
        node_may_transcribe, recording_refused_response)
    from backend.utils.recording_limits import too_many_uploads_response
    entry = db.session.get(Node, entry_id)
    if not node_may_transcribe(entry):
        return (recording_refused_response(entry.ai_usage, _user())
                or _say(NOT_FOUND))
    # The entry's earlier recording, still being transcribed: one after the
    # other, so that each finds the words of the one before.
    if _transcript_status(call, entry_id, deadline) in IN_WORK:
        return _still_transcribing(entry_id)
    state = CallState(call)
    if (recording_expected(state, entry_id)
            and recorded_before(state, entry_id)):
        from backend.utils.spend import spend_cap_response, user_is_capped
        if user_is_capped(_user()):
            response, status = spend_cap_response(_user())
            return jsonify({**response.get_json(), "entry_id": entry_id,
                            "reply_id": None}), status
    refused = too_many_uploads_response(current_user.id)
    if refused is not None:
        return refused
    try:
        with one_at_a_time(call.user_id):
            if not take_recording(state, call, entry_id, seconds):
                return jsonify({
                    "error": "This recording can't be turned into text. "
                             "It is saved with your entry.",
                    "code": "recording_not_expected",
                    "entry_id": entry_id, "reply_id": None}), 409
    except CallBusy:
        return _say(BUSY)
    quiet_update(entry_id, transcription_status="pending",
                 transcription_error=None,
                 audio_pending_seconds=seconds,
                 upload_activity_at=datetime.utcnow())
    db.session.commit()
    path = str(AUDIO_STORAGE_ROOT / url.replace("/media/", "", 1))
    task = transcribe_audio.delay(entry_id, path, file.filename,
                                  keep_words=True)
    quiet_update(entry_id, transcription_task_id=getattr(task, "id", None))
    db.session.commit()
    return None


IN_WORK = ("pending", "processing")


def _transcript_status(call, entry_id, deadline):
    """The state of the entry's transcription once it is no longer being
    worked on, or as it is at *deadline*; "gone" without the entry."""
    while True:
        db.session.rollback()
        entry = call_entry(entry_id, call)
        if entry is None:
            return "gone"
        status = entry.transcription_status
        if status not in IN_WORK or time.monotonic() >= deadline:
            return status
        time.sleep(0.25)


def _still_transcribing(entry_id):
    return jsonify({"entry_id": entry_id, "reply_id": None,
                    "code": "still_transcribing"}), 202


def _with_transcript(call, entry_id, deadline):
    """Wait for the entry's transcript, then start its reply."""
    status = _transcript_status(call, entry_id, deadline)
    if status in IN_WORK:
        return _still_transcribing(entry_id)
    entry = call_entry(entry_id, call)
    if entry is None:
        return _say(NOT_FOUND)
    text = entry.get_content() or ""
    if status == "failed" or text.strip() in ("", WAITING_FOR_RECORDING):
        return jsonify({"entry_id": entry_id, "reply_id": None,
                        "error": entry.transcription_error
                        or "Loore couldn't hear any words in this.",
                        "code": "no_words"}), 422
    if request.form.get("reply") == "0":
        return jsonify({"entry_id": entry_id, "reply_id": None,
                        "text": text})
    try:
        with one_at_a_time(call.user_id):
            state = CallState(call)
            entry = call_entry(entry_id, call)
            if entry is None:
                return _say(NOT_FOUND)
            if recording_expected(state, entry_id):
                # They went on meanwhile: the reply comes after that
                # recording.
                return _still_transcribing(entry_id)
            started = reply_under(entry, call)
            if started is not None:
                body, code = {"entry_id": entry_id,
                              "reply_id": started}, 200
            elif state.get("final"):
                # Stop has its own answer.
                body, code = {"entry_id": entry_id, "reply_id": None}, 200
            else:
                body, code = _reply(call, state, _user(), entry,
                                    request.form.get("silent") == "1",
                                    {"turn_received": time.time()})
    except CallBusy:
        return _say(BUSY)
    return jsonify({**body, "text": text}), code


@call_bp.route("/end", methods=["POST"])
@login_required
@callers_only
def end():
    """The call is over: ``{entry_id}``. Words not yet sent become an
    entry without a reply; with ``recording`` true the entry waits for its
    recording. Also as a beacon, when the page closes.

    ``session``: the recording that ran along, when the page is left
    without Stop. While words are unsent it is what holds them, and more of
    them than the page knows: no entry is written, and the Voice page
    offers to go on with the recording, as after any that was interrupted.
    Only when none of its sound has arrived yet, the words become an entry
    here, and the recording goes on with that one. The same offer is made
    when live has heard no word at all, or (``unheard`` true) sound it has
    no word of since the last answer: only what was answered is let go."""
    data = _json()
    call = _call(data)
    if call is None:
        return _say(CALL_OVER)
    return _once(call, data, lambda state, key: _end(call, state, data))


def _end(call, state, data):
    user = _user()
    text = data.get("text")
    text = text.strip() if isinstance(text, str) else ""
    if len(text) > MAX_TURN_CHARS:
        return TOO_LONG
    try:
        parent_id = _id(data.get("parent_id"))
    except ValueError:
        return NOT_FOUND
    session = _session(data)
    draft = (call_recording.own_recording(session, user.id)
             if session else None)
    has_words = bool(text) or data.get("recording") is True
    # Nothing live has a word of is ever deleted unasked: neither a
    # recording in which it heard none at all, nor sound it could not write
    # down.
    unheard = not has_words and (
        data.get("unheard") is True or state.newest()[0] is None)
    if draft is not None and (
            unheard or has_words and call_recording.holds_sound(draft)):
        charge_transcription(call, data.get("seconds"), len(text))
        place = (alive_place(parent_id, user.id)[0]
                 if parent_id is not None else None)
        if place is not None and _in_its_thread(call, place):
            draft.parent_id = place.id
        db.session.commit()
        return {"entry_id": None, "recording": True}, 200
    if not has_words:
        charge_transcription(call, data.get("seconds"))
        db.session.commit()
        if draft is not None:
            _nothing_unsent(state, draft, user)
        return {"entry_id": None}, 200
    text = text or WAITING_FOR_RECORDING
    # Sent twice (a beacon beside the request it was to replace, or a turn
    # whose answer never came): the entry that is there.
    newest = state.newest()[0]
    known = call_entry(newest, call) if newest else None
    if (known is not None
            and (known.get_content() == text or was_said(known, text))
            and _is_under(known, parent_id, user.id)):
        return {"entry_id": known.id}, 200
    entry, refused = _write(call, user, text, parent_id, None,
                            data.get("seconds"), len(text))
    if refused is not None:
        return refused
    entry_id = entry.id
    state.put(entry=entry_id, reply=None)
    if data.get("recording") is True:
        expect_recording(state, entry_id)
    if draft is not None:
        link_recording(session, call, entry_id)
    return {"entry_id": entry_id}, 200


def _nothing_unsent(state, draft, user):
    """The page was left when all that was said is in the thread, and
    answered: the running recording is over. If the page had no time to
    send the last entry's own recording, this one becomes it."""
    linked = linked_entry(draft.session_id, user.id)
    if linked is None or linked[1] is None:
        call_recording.drop(draft)
        return
    reply_id = state.newest()[1]
    reply = db.session.get(Node, reply_id) if reply_id else None
    there = reply is not None and reply.deleted_at is None
    call_recording.end(draft, linked[1], {
        "reply_id": reply_id if there else None,
        "error": "The conversation ended here."}, seconds=10)


def _is_under(entry, parent_id, user_id):
    """Whether *entry* was written for a request that named *parent_id*:
    directly under that place, or under the Voice prompt put there. A
    reply may have failed since: any step of it."""
    place = (alive_place(parent_id, user_id)[0]
             if parent_id is not None else None)
    places = {place.id if place is not None else None}
    if parent_id is not None:
        places |= {node.id for node in reply_nodes(parent_id, user_id)}
        # Under the closing text of the conversation before.
        below = below_closing(place, user_id)
        places.add(below.id if below is not None else None)
    above = db.session.get(Node, entry.parent_id) if entry.parent_id else None
    return above is not None and (
        above.id in places
        or (above.get_prompt_key() is not None
            and above.parent_id in places))
