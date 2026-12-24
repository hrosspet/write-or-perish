"""Send pressed again after a lost answer saves an entry once (#1008).

On a weak connection the entry can be saved while its answer is lost. The
form then still holds the text, and the person presses Send again. A form
sends a random ``send_key`` with its entry, the same one until an answer
arrives. The entry keeps a digest of that key and of what was sent
(``Node.send_key``), and a request with the same digest is answered with
the entry that is there. docs/SEND-ONCE.md says what a client sends and
gets.

- **What counts as the same press**: the key, the place, the text, the
  privacy, the AI usage, and whether it starts an agentic session, all as
  the request says them. Any of them changed gives another digest, so the
  change is saved as an entry of its own and never hidden behind the first.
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

from flask import abort, current_app, jsonify, make_response
from flask_login import current_user
from sqlalchemy import text

from backend.extensions import db
from backend.models import Node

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


def digest_of(data, place=None, agentic=False, content=None):
    """What is stored for the request *data* (a JSON body or a form), or
    None when it carries no key. *place* is the entry it is written under,
    as the request names it; *content* stands in for the text where there
    is none (an uploaded file)."""
    key = data.get("send_key")
    if key in (None, ""):
        return None
    if not isinstance(key, str) or len(key) > MAX_KEY_LENGTH:
        abort(make_response(jsonify({"error": "Invalid send_key"}), 400))
    sent = [
        key, None if place in (None, "") else str(place), bool(agentic),
        data.get("entry"), data.get("privacy_level"), data.get("ai_usage"),
        data.get("content") if content is None else content,
    ]
    return hashlib.sha256(json.dumps(sent).encode("utf-8")).hexdigest()


def begin(data, place=None, agentic=False, content=None):
    """(digest, entry): the key of this press, taken until the
    transaction ends, and the entry an earlier request of the same press
    saved, or None. Called before a route writes or refuses anything: what
    it would refuse now (a day's last public reply, the usage limit) may be
    full because of that very entry."""
    digest = digest_of(data, place, agentic, content)
    if digest is None:
        return None, None
    hold(digest)
    return digest, _saved_entry(digest)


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
            abort(make_response(jsonify(
                {"error": STILL_SAVING_ERROR, "code": STILL_SAVING}), 503))
        time.sleep(RETRY_SECONDS)


def _try_lock(digest):
    """Whether the key is free, and then this transaction's. Never waits.
    Other databases (SQLite in the tests) take no lock."""
    if db.session.get_bind().dialect.name != "postgresql":
        return True
    number = int.from_bytes(bytes.fromhex(digest)[:4], "big", signed=True)
    return db.session.execute(
        text("SELECT pg_try_advisory_xact_lock(:namespace, :number)"),
        {"namespace": _LOCK_NAMESPACE, "number": number}).scalar()


def _saved_entry(digest):
    """The account's entry saved with *digest*. One that was deleted
    meanwhile gives the key up: whoever sends the text again wants it
    saved, so a new entry is made."""
    entry = Node.query.filter_by(
        human_owner_id=current_user.id, send_key=digest).first()
    if entry is not None and entry.deleted_at is not None:
        give_up_key(entry)
        return None
    return entry


def give_up_key(entry):
    """*entry* is not the answer after all: the caller makes a new one with
    the key, in this transaction."""
    Node.query.filter_by(id=entry.id).update(
        {Node.send_key: None, Node.updated_at: Node.updated_at},
        synchronize_session=False)


def saved_before(user_id, data, place=None, agentic=False):
    """The live entry an earlier request of this press saved, or None,
    for a check that runs before the route (utils/free_period): takes
    nothing and writes nothing."""
    digest = digest_of(data, place, agentic)
    return digest and Node.query.filter_by(
        human_owner_id=user_id, send_key=digest, deleted_at=None).first()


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
