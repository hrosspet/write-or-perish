"""Send pressed again after a lost answer saves an entry once (#1008).

On a weak connection the entry can be saved while its answer is lost. The
form then still holds the text, and the person presses Send again. A form
sends a random ``send_key`` with its entry, the same one until an answer
arrives. The entry keeps a digest of that key and of what was sent
(``Node.send_key``), and a request with the same digest is answered with
the entry that is there. docs/SEND-ONCE.md says what a client sends and
gets.

- **What counts as the same press**: the key, the place, the text, the
  privacy, the circles and people it is shared with, the AI usage, and
  whether it starts an agentic session, all as the request says them. Any of them changed gives another digest, so the
  change is saved as an entry of its own and never hidden behind the first.
- **One decision** (same_press): whether a request is the same press as an
  entry is decided here alone, for the routes and for any check before them.
- **While the first request runs**, a second one asks for the key every
  RETRY_SECONDS and gives up after WAIT_SECONDS with 503
  ``still_saving``. It waits here and never inside the database, so it
  holds neither a connection nor a lock meanwhile.
- **After a request that ended half way** the next one goes on from what
  is saved: a reply that was asked for and isn't there is made then.
- **A key reads nothing**: it is looked up among the account's own
  entries, and only together with the whole text.

A request without a key goes on as if this module weren't there.
"""
import hashlib
import json
import time

from flask import abort, current_app, jsonify, make_response, request
from flask_login import current_user
from sqlalchemy import text

from backend.extensions import db
from backend.models import Draft, Node, NodeTranscriptChunk

# INTRODUCED HEURISTICS (named in the PR). Saving an entry takes well under
# a second; three seconds covers a slow one and is short enough to wait for
# in front of the form.
WAIT_SECONDS = 3.0
RETRY_SECONDS = 0.1
MAX_KEY_LENGTH = 64

STILL_SAVING = "still_saving"
STILL_SAVING_ERROR = (
    "This entry is still being saved. Press Send again in a moment.")

# The first key of the two-key advisory lock: a fixed number naming "one
# press of Send", distinct from utils/todo_lock (477001),
# utils/recording_limits (694001), utils/llm_nodes (731001) and
# utils/trial_alerts (738001).
_LOCK_NAMESPACE = 1008001
_ANSWER_ONLY = "loore.send_once.answer_only"


def typed(data):
    """What tells one press of Send from another for a text saved under the
    entry its body names (POST /nodes/): the arguments of same_press and
    begin. Kept here, so that a check before the route asks with the same
    ones as the route."""
    return {"data": data, "place": data.get("parent_id")}


def recorded(data, session_id):
    """The same for a recording saved as an entry (save-as-node)."""
    return {"data": data, "place": data.get("parent_id"),
            "agentic": data.get("agentic"), "session_id": session_id}


def same_press(user_id, data, **press):
    """THE decision: the live entry of the account that an earlier request
    of this very press saved, or None when this request would save a new
    one. The routes ask it through begin(); a check that stands before a
    route asks it here (utils/free_period), so the two can't differ. Takes
    nothing and writes nothing."""
    return _entry_of(user_id, _digest(user_id, data, **press),
                     press.get("session_id"))


def answer_only(req):
    """A check let *req* through only because same_press found its entry:
    the route answers with that entry and saves nothing (begin)."""
    req.environ[_ANSWER_ONLY] = True


def begin(data, **press):
    """(digest, entry): the key of this press, taken until the transaction
    ends, and the entry of same_press, or None. Called before a route
    writes or refuses anything: what it would refuse now (a day's last
    public reply, the usage limit) may be full because of that very entry.
    A new entry is saved with the digest."""
    digest = _digest(current_user.id, data, **press)
    if digest is None:
        return None, None
    hold(digest)
    entry = _entry_of(current_user.id, digest, press.get("session_id"))
    if entry is None:
        if request.environ.get(_ANSWER_ONLY):
            # The entry was there a moment ago (deleted since): the next
            # press meets the check again.
            _abort_still_saving()
        # An entry that has this key and isn't the answer (deleted, or
        # another recording) gives it to the one made now, in a step of
        # its own: committed, so the key is taken again, and another
        # request may have saved this press or used the key meanwhile. A
        # request that ends after this step leaves no entry with the key,
        # and the next press makes the one this would have made.
        while entry is None and _take_key_away(digest):
            hold(digest)
            entry = _entry_of(current_user.id, digest,
                              press.get("session_id"))
    return digest, entry


def _take_key_away(digest):
    """Whether an entry of the account's had the key; it has none now."""
    entry = Node.query.filter_by(
        human_owner_id=current_user.id, send_key=digest)
    if entry.with_entities(Node.id).first() is None:
        return False
    # key_share: a reply being written under that entry doesn't count as a
    # change of it.
    if entry.with_entities(Node.id).with_for_update(
            skip_locked=True, key_share=True).first() is None:
        # Another request is changing that entry: the next press meets it
        # changed.
        _abort_still_saving()
    entry.update({Node.send_key: None, Node.updated_at: Node.updated_at},
                 synchronize_session=False)
    db.session.commit()
    return True


def _digest(user_id, data, place=None, agentic=False, content=None,
            session_id=None):
    """What is stored for the request *data* (a JSON body or a form), or
    None when it carries no key. *place* is the entry it is written under,
    as the request names it; *content* stands in for the text where there
    is none (an uploaded file)."""
    key = data.get("send_key")
    if key in (None, ""):
        return None
    if not isinstance(key, str) or len(key) > MAX_KEY_LENGTH:
        abort(make_response(jsonify({"error": "Invalid send_key"}), 400))
    if content is None:
        content = data.get("content")
        if session_id and "content" not in data:
            content = _text_of_recording(user_id, session_id)
    sent = [
        key, None if place in (None, "") else str(place), bool(agentic),
        data.get("entry"), data.get("privacy_level"), data.get("ai_usage"),
        content,
    ]
    shared_with = _audience_of(data)
    if shared_with:
        sent.append(shared_with)
    return hashlib.sha256(json.dumps(sent).encode("utf-8")).hexdigest()


def _audience_of(data):
    """Who the request shares its entry with (circles.apply_requested_
    sharing), in one order whatever the form's was. A request that chooses
    nobody, and one whose form sends the choice in a second step, has
    nothing here."""
    from backend.utils.circles import split_names
    circles = data.get("circle_ids")
    chosen = {
        "circle_ids": sorted(
            str(i) for i in (circles if isinstance(circles, list) else [])),
        "circle_usernames": sorted(
            name.lower() for name in split_names(data.get("circle_usernames"))),
        "share_path": bool(data.get("share_path")),
        "circle_reads_only_thread": bool(data.get("circle_reads_only_thread")),
    }
    return {name: value for name, value in chosen.items() if value}


def _text_of_recording(user_id, session_id):
    """The text a save of the recording without a text of its own keeps:
    the draft's, or, when it is saved already, its entry's."""
    draft = _open_recording(user_id, session_id)
    if draft is not None:
        return draft.get_content()
    from backend.utils.node_split import split_chain_parts
    entry = Node.query.join(
        NodeTranscriptChunk, NodeTranscriptChunk.node_id == Node.id).filter(
        NodeTranscriptChunk.session_id == session_id,
        Node.human_owner_id == user_id, Node.deleted_at.is_(None)).first()
    return None if entry is None else "".join(
        part.get_content() or "" for part in
        [entry, *split_chain_parts(entry)])


def _open_recording(user_id, session_id):
    return Draft.query.filter_by(
        session_id=session_id, user_id=user_id).first()


def _entry_of(user_id, digest, session_id=None):
    """The live entry saved with *digest*, unless this request is another
    recording than the entry's: an entry holds the sound of one, so the
    same words recorded again are an entry of their own."""
    entry = digest and Node.query.filter_by(
        human_owner_id=user_id, send_key=digest, deleted_at=None).first()
    if not entry or not session_id \
            or _open_recording(user_id, session_id) is None:
        return entry or None
    other = not entry.streaming_transcription or NodeTranscriptChunk.query \
        .filter(NodeTranscriptChunk.node_id == entry.id,
                NodeTranscriptChunk.session_id != session_id).count() > 0
    return None if other else entry


def hold(digest):
    """Take the key for the rest of the current transaction. A route that
    commits more than once takes it again for each step after the first.
    While another request has it: asked again until WAIT_SECONDS are over,
    then 503. The caller has nothing uncommitted. No key: nothing."""
    if digest is None:
        return
    give_up = time.monotonic() + WAIT_SECONDS
    while not _try_lock(digest):
        db.session.rollback()
        if time.monotonic() >= give_up:
            _abort_still_saving()
        time.sleep(RETRY_SECONDS)


def _abort_still_saving():
    """503, with the key given back. Nothing is uncommitted here."""
    db.session.rollback()
    abort(make_response(jsonify(
        {"error": STILL_SAVING_ERROR, "code": STILL_SAVING}), 503))


def _try_lock(digest):
    """Whether the key is free, and then this transaction's. Never waits.
    Other databases (SQLite in the tests) take no lock."""
    if db.session.get_bind().dialect.name != "postgresql":
        return True
    number = int.from_bytes(bytes.fromhex(digest)[:4], "big", signed=True)
    return db.session.execute(
        text("SELECT pg_try_advisory_xact_lock(:namespace, :number)"),
        {"namespace": _LOCK_NAMESPACE, "number": number}).scalar()


def agentic_root_id(entry, place=None):
    """The prompt entry a route put above *entry* when it saved it: its
    parent, unless that is *place*, the entry it was written under."""
    if entry.parent_id is None or str(entry.parent_id) == str(place):
        return None
    parent = db.session.get(Node, entry.parent_id)
    return parent.id if parent is not None and parent.is_system_prompt \
        else None


def reply_to_saved_entry(tip, model_id=None):
    """The automatic Text-mode reply to a saved entry whose last part is
    *tip*, as fields of the route's answer: ``llm_node_id`` and
    ``task_id`` of the reply that is there or is made now, or why there is
    none (``spend_capped``, ``llm_error``, ...). The entry's settings
    decide, as they are now. The entry is committed: its writing is never
    held up by the limit or by a reply that fails, only the reply is
    skipped, as in /textmode/start."""
    from backend.utils.error_privacy import describe_exception
    from backend.utils.llm_nodes import (
        AIUsageRefused, ReadOnlyModelRefused, TooManyReplies,
        auto_generate_refusal, create_llm_placeholder,
        pick_model_for_generation,
    )
    from backend.utils.node_deletion import ParentDeletedError
    from backend.utils.placeholders import UserExportValidationError
    from backend.utils.spend import spend_capped_fields, user_is_capped
    from backend.utils.subscriptions import subscription_required_fields
    from backend.utils.thread_size import ThreadTooLong

    reply = Node.query.filter_by(
        parent_id=tip.id, node_type="llm",
        human_owner_id=current_user.id).order_by(Node.id).first()
    if reply is not None:
        return {} if reply.deleted_at is not None else {
            "llm_node_id": reply.id, "task_id": reply.llm_task_id}
    auto_off = auto_generate_refusal(privacy_level=tip.privacy_level)
    if auto_off is not None:
        return {"llm_error": auto_off.message,
                "llm_error_code": auto_off.code}
    skipped = subscription_required_fields(current_user, thread_id=tip.id)
    if user_is_capped(current_user):
        return spend_capped_fields(current_user)
    if skipped:
        # Payments on, no AI replies for this account (#438).
        return skipped
    tip_id = tip.id
    try:
        llm_node, task_id = create_llm_placeholder(
            tip_id, model_id or pick_model_for_generation(tip, current_user),
            current_user.id, ai_usage=tip.ai_usage, source_mode="textmode")
        db.session.commit()
        return {"llm_node_id": llm_node.id, "task_id": task_id}
    except (UserExportValidationError, ParentDeletedError, AIUsageRefused,
            ReadOnlyModelRefused, ThreadTooLong, TooManyReplies) as e:
        # A thread above that keeps AI out (AIUsageRefused), a read-only
        # model asked to reply (ReadOnlyModelRefused), a thread too long
        # for another reply (ThreadTooLong, #648), or the account's
        # replies in progress at their bound (TooManyReplies) skips the
        # reply the same way: the entry is saved.
        db.session.rollback()
        # The message is written for the user (llm_error); the log keeps
        # the type.
        current_app.logger.warning(
            "LLM reply skipped for saved entry %s: %s",
            tip_id, describe_exception(e))
        fields = {"llm_error": str(e)}
        if isinstance(e, (AIUsageRefused, ReadOnlyModelRefused,
                          ThreadTooLong, TooManyReplies)):
            fields["llm_error_code"] = e.code
        return fields
