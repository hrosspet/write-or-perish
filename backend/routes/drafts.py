from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from backend.utils.error_privacy import describe_exception
from sqlalchemy.exc import IntegrityError
from backend.models import Draft, Node, NodeTranscriptChunk
from backend.extensions import db
from backend.utils import draft_forms, send_once
from backend.utils.privacy import (
    can_user_edit_node, validate_ai_usage, validate_privacy_level,
)
from backend.utils.proposals import PROPOSAL_TOOLS
import uuid
import pathlib
import os
import shutil
from datetime import datetime
from backend.utils.audio_storage import (
    is_storage_id, move_session_audio_to_node, storage_path,
)
from backend.utils.encryption import stage_encrypted_file
from backend.utils.client_platform import request_client
from backend.utils.draft_settings import (
    chosen_settings, settings_for_form, store_settings,
)
from backend.utils.recording_limits import (
    FORM_OVERHEAD_BYTES, LONGEST_RECORDING_TEXT, MAX_STREAMING_CHUNK_BYTES,
    NOT_ANNOUNCED_TEXT,
)
from backend.utils.request_size import LONG_TEXT_MAX_BODY_BYTES, body_limit
from backend.utils.recording_device import (
    SessionBusy, claim_session, is_taken_over, is_taken_over_locked,
    lock_writer_key, request_device_key, session_busy_response,
    taken_over_response, valid_device_key,
)
from backend.utils.llm_nodes import (
    ai_usage_refused_response, pick_model_for_generation, voice_turn_model,
    voice_turn_refusal,
)
from backend.utils.spend import require_spend_headroom
from backend.utils.webm_utils import (
    chunk_is_init_bearing, persist_init_segment,
)
from backend.utils.streaming_session import (
    draft_user_node_id, not_live_clause, release_session, session_is_live,
    stamp_session_alive,
)

drafts_bp = Blueprint("drafts_bp", __name__)


@drafts_bp.before_request
def _refuse_malformed_session_id():
    """A <session_id> in the URL names a folder on disk: one that is not a
    plain folder name (audio_storage.is_storage_id) gets the same 404 as
    a session that does not exist."""
    session_id = (request.view_args or {}).get("session_id")
    if session_id is not None and not is_storage_id(session_id):
        return jsonify({
            "error": "Streaming session not found",
            "code": "session_not_found",
        }), 404
    return None


def _session_dir(user_id, session_id):
    """drafts/<user_id>/<session_id> under AUDIO_STORAGE_ROOT."""
    return storage_path(AUDIO_STORAGE_ROOT, "drafts", user_id, session_id)


# Proposal-pending drafts (created by the agentic loop's _auto_create_drafts,
# consumed by apply_* / the proposal REST routes) live in the same Draft table
# but are NOT composing/input drafts. They are keyed on the proposal node's id
# via parent_id — which collides with the input draft a user composes when
# replying under that same node. The input-draft endpoints (get/save/delete)
# must therefore exclude these labels, or composing a text reply under a
# proposal node would hijack and then delete the pending proposal draft
# (breaking "yes, send it" / "apply those changes" text confirmation). #158.
# A write tool call kept for the user's approval (utils/tool_approvals)
# is keyed on its reply node the same way.
_PROPOSAL_DRAFT_LABELS = tuple(PROPOSAL_TOOLS) + (
    "tool_pending", "tool_deciding")

# The labels a recording may carry, as the web and iPhone recorders send
# them: "Voice" (voice mode) or none (dictation). "Reflect" and "Orient"
# are the older workflow pages' labels, which finalize still names. Only
# the server sets a proposal label, on the user's own AI reply
# (utils/proposals).
_RECORDING_LABELS = ("Voice", "Reflect", "Orient")


def _recording_label_error(label):
    """A 400 response unless *label* is one a recording may carry."""
    if label is None or label in _RECORDING_LABELS:
        return None
    return jsonify({"error": "Invalid label"}), 400


def _exclude_proposal_drafts(query):
    """Restrict an input-draft query so it never matches proposal-pending
    drafts that happen to share the same (parent_id, node_id)."""
    return query.filter(
        db.or_(
            Draft.label.is_(None),
            Draft.label.notin_(_PROPOSAL_DRAFT_LABELS),
        )
    )


def _input_drafts(node_id, parent_id):
    """The current user's input drafts for one writing context (an edit of
    *node_id*, or a new entry under *parent_id*, top level when None),
    newest first. GET, POST and DELETE all start here, so autosave writes
    the row GET restores and a send deletes that same row.

    Never a proposal-pending draft (#158), nor a recording the server
    chain already saved as a node (llm_node_id / streaming_warning). Such
    a row waits for its SSE all_complete, or, when the client polls
    /status instead (the iPhone app always does), for the next
    streaming/init's _cleanup_stale_drafts. Picked as "the" draft with no
    ordering, it took the typed text out of GET's sight, and a send
    deleted it in place of the typed draft, which then came back with the
    entry just sent.
    """
    query = Draft.query.filter_by(user_id=current_user.id)
    query = _exclude_proposal_drafts(query)
    query = query.filter(Draft.llm_node_id.is_(None),
                         Draft.streaming_warning.is_(None))
    if node_id:
        query = query.filter_by(node_id=node_id)
    else:
        query = query.filter_by(node_id=None)
        if parent_id:
            query = query.filter_by(parent_id=parent_id)
        else:
            query = query.filter_by(parent_id=None)
    return query.order_by(Draft.updated_at.desc(), Draft.id.desc())


def _no_session_in_progress_clause():
    """Every Draft except a session still in 'recording', live or left
    behind (#320), or in 'finalizing' (its finalize task is turning it
    into a node). Those end only through the task, save-as-node or
    /streaming/<id>/discard: typed text never goes into their row (it
    would overwrite the transcript), and deleting the input draft never
    takes them (it would lose the turn and orphan its audio)."""
    return db.or_(
        Draft.streaming_status.is_(None),
        Draft.streaming_status.notin_(('recording', 'finalizing')),
    )


def _older_than_entry(draft, node):
    """The edit draft was written on an older version of its entry.

    A draft that knows the entry's text its form was opened on
    (Draft.base_content): when that is no longer the entry's text. This
    holds also when the form kept typing after the entry changed elsewhere,
    and after an edit Save was refused for a newer version: reopened, the
    form shows the entry as it is now and offers the draft instead of
    loading it, so its Save can't put the older text back. A draft saved
    by a client that doesn't send the base: when it was last saved before
    the entry changed (#761; any change to the entry counts)."""
    base = draft.get_base_content()
    if base is not None:
        return base != (node.get_content() or "")
    return bool(draft.updated_at and node.updated_at
                and draft.updated_at < node.updated_at)


def _edit_drafts(node_id, form=None):
    """The current user's typed edit drafts of *node_id*, newest first;
    those that *form* gets when it opens, for a client that names it."""
    rows = _input_drafts(node_id, None).filter(
        _no_session_in_progress_clause(), Draft.session_id.is_(None))
    return rows if form is None else draft_forms.for_opening(rows, form)


# Edit drafts (#799 review). A typed edit draft belongs to the entry's text
# its form was opened on (Draft.base_content). An edit form's typing goes
# into the row written on the same text, or into a new row; an autosave
# never deletes another row. Opening the form loads the row written on the
# entry's current text and offers the newest row written on an older one
# beside it (_kept_older_edit); any other row is offered once that one is
# used or discarded. Only the person deletes a row: Discard, or a Save,
# which names the rows its form showed (delete_draft's draft_id). So no
# typing is deleted unseen, whichever device typed last.
#
# A client that names its form (utils/draft_forms, A.246) needs less: its
# typing goes into its own row, in every place, and _row_for_base and
# _kept_older_edit are for the clients that don't.

def _row_for_base(node, base):
    """The edit draft an edit form opened on the text *base* saves into:
    the newest row written on that text; else the row GET loads as
    current (_current_edit_draft), when a client that sends no base saved
    it (the form loaded it, so its typing continues it, even when an older
    row was saved after it: #799 second review); else None (a new row).
    Never one with a key (_unnamed_draft)."""
    for row in _edit_drafts(node.id).filter(Draft.form_key.is_(None)):
        if row.get_base_content() == base:
            return row
    current = _current_edit_draft(node)
    if (current is not None and current.form_key is None
            and current.get_base_content() is None):
        return current
    return None


def _current_edit_draft(node, form=None):
    """The newest typed edit draft written on the entry's current text (or,
    from a client that sends no base, not saved before its last change),
    or None."""
    for row in _edit_drafts(node.id, form):
        if not _older_than_entry(row, node) and not (
                form and _changes_nothing(row, node)):
            return row
    return None


def _changes_nothing(draft, node):
    """An edit draft with the settings of its entry and its text, or the text
    it was written on: a change that was taken back, or a Save whose answer
    was lost. There is nothing to offer in it, and it must not hide another
    one (#1024)."""
    return (draft.session_id is None
            and draft.privacy_level in (None, node.privacy_level)
            and draft.ai_usage in (None, node.ai_usage)
            and draft.get_content() in (node.get_content() or "",
                                        draft.get_base_content()))


def _kept_older_edit(node, newest):
    """The older edit kept beside the newest edit draft (#766 review): the
    newest row saved before the entry's last change, when the person has
    typed since. None when there is none, or when it holds the newest
    draft's own text (nothing to offer)."""
    newest_content = newest.get_content()
    for row in _edit_drafts(node.id).filter(Draft.id != newest.id):
        if not _older_than_entry(row, node):
            continue
        if row.get_content() == newest_content:
            return None
        return row
    return None


def _offered(draft, form, node=None, parent=None):
    """``older_draft``, as GET answers it beside the draft the form gets.
    *node*, *parent*: as for settings_for_form."""
    older = {
        "id": draft.id,
        "content": draft.get_content(),
        "updated_at": draft.updated_at.isoformat() + "Z",
        **settings_for_form(draft, current_user, node=node, parent=parent),
    }
    if form is not None:
        older["version"] = draft_forms.version(draft)
        if node is not None:
            older["older_than_entry"] = _older_than_entry(draft, node)
    return older


def _dead_session_clause():
    """A recording session with no sign of life within the liveness window
    (#320) and not one chunk stored. Most were left before their first
    chunk (the iPhone app told the server nothing on leaving the Voice
    screen; the web releases the session but keeps it). The voice banner
    skips it (/interrupted lists sessions with chunks only); shown in the
    writing form, where DELETE never takes a recording, it came back after
    every send and discard, holding whatever autosave had put in it.

    Hidden, not deleted: a phone that lost its connection before chunk 0
    was stored still holds that chunk and uploads it later, which brings
    the session back as a recording to recover (PR #427 review)."""
    has_chunks = db.exists().where(
        NodeTranscriptChunk.session_id == Draft.session_id)
    return db.and_(
        Draft.session_id.isnot(None),
        Draft.streaming_status.isnot(None),
        Draft.streaming_status == 'recording',
        not_live_clause(),
        ~has_chunks,
    )


def _parent_error(parent_id):
    """An error response when *parent_id* names a node the current user
    may not build on (missing, or not visible to them: 404), else None.
    No parent is fine. A parent the user could see before it was deleted
    passes: callers keep their own handling of deleted parents."""
    if not parent_id:
        return None
    try:
        pid = int(parent_id)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid parent_id"}), 400
    from backend.utils.node_deletion import parent_visibility_error
    return parent_visibility_error(Node.query.get(pid), current_user.id)


def _live_parent_error(parent_id):
    """_parent_error, and a 410 for a parent that has been deleted, as
    POST /drafts/ answers."""
    err = _parent_error(parent_id)
    if err is not None or not parent_id:
        return err
    if Node.query.get(int(parent_id)).deleted_at is not None:
        return jsonify({"error": "Parent node has been deleted"}), 410
    return None


def _editable_node(node_id):
    """(node, None) when the current user may edit the node *node_id*
    (can_user_edit_node), else (None, a 404 response): a node the user
    cannot edit gets the same 404 as one that does not exist. A deleted
    node the user could edit is returned; callers handle deletion."""
    node = Node.query.get(node_id)
    if node is None or not can_user_edit_node(node):
        return None, (jsonify({"error": "Node not found"}), 404)
    return node, None


# Audio storage root - same as in nodes.py
AUDIO_STORAGE_ROOT = pathlib.Path(
    os.environ.get("AUDIO_STORAGE_PATH", "data/audio")
).resolve()


def _mime_family(m: str) -> str:
    """Return the MIME family prefix (substring before `;`) lowercased.

    Browsers disagree on whether `mediaRecorder.mimeType` retains codec
    params after construction (Safari may report 'audio/mp4', Chrome
    'audio/mp4;codecs=mp4a.40.2'). We persist and compare on the family
    only so chunk-N mime checks can't be defeated by codec-string drift.
    """
    return (m or '').split(';', 1)[0].strip().lower()


@drafts_bp.route("/", methods=["GET"])
@login_required
def get_draft():
    """
    Get a draft for the current user.
    Query params:
      - node_id: If editing an existing node (optional)
      - parent_id: If creating a new node under a parent (optional)
      - form_key: The form that asks (optional, utils/draft_forms). It then
        gets the drafts' ``version`` and, in every place, the ``older_draft``
        that lies under the one it gets.

    Returns the draft if found, or 404 if no draft exists.
    ``privacy_level`` and ``ai_usage``: what the form takes over, null where
    nothing was chosen by hand (utils/draft_settings).
    Drafts are private - only the owner can access them.
    """
    form = draft_forms.of_query(request.args)
    node_id = request.args.get("node_id", type=int)
    parent_id = request.args.get("parent_id", type=int)

    # Validate node_id if provided - user must own the node OR be LLM
    # requester (parent node owner); any other node answers 404.
    node = parent = None
    if node_id:
        node, err = _editable_node(node_id)
        if err is not None:
            return err
        # Soft-deleted target — treat as gone (per plan §17). The
        # underlying Draft row is left alone so a future "rescue
        # interrupted drafts" UI could surface it; at the GET-by-target
        # entry point, behave as if no draft exists.
        if node.deleted_at is not None:
            return jsonify({"error": "Node not found"}), 404

    # Plan §17 parent_id branch: if the parent has been soft-deleted,
    # we still want to surface the user's in-progress writing — but
    # rebound to a top-level draft (parent_id=None) and flag a UI
    # warning. We resolve this by reading parent.deleted_at first;
    # the draft-fetch logic below decides the actual lookup key.
    parent_deleted = False
    if parent_id:
        parent = Node.query.get(parent_id)
        if parent is not None and parent.deleted_at is not None:
            parent_deleted = True

    # The most recent input draft (stale empty drafts must not hide newer
    # ones with actual content or stored audio chunks). Even under a
    # soft-deleted parent, the lookup uses the original parent_id so the
    # user's saved content comes back (with a warning); the response
    # below null-rebinds the parent_id field per plan §17. A draft saved
    # as a node with a streaming_warning (spend cap, #341, or a refused
    # placeholder) is not restored: it would save the transcript twice.
    query = _input_drafts(node_id, parent_id)

    # A session another tab is recording right now is not a draft to
    # load here: this view would auto-recover it, which completes it
    # under the recording tab (#320). Nor a dead one: it holds no audio,
    # and nothing the form does would end it.
    query = query.filter(not_live_clause(), db.not_(_dead_session_clause()))
    if form is not None:
        query = draft_forms.for_opening(query, form)

    draft = next((row for row in query if not (
        node_id and form and _changes_nothing(row, node))), None)

    if not draft:
        return jsonify({"error": "No draft found"}), 404

    if node_id and draft.session_id is None:
        # The row written on the entry's current text loads, even when a
        # row written on an older one was saved after it (two devices); the
        # older one is offered beside it (below).
        draft = _current_edit_draft(node, form) or draft

    response_data = {
        "id": draft.id,
        "content": draft.get_content(),
        "node_id": draft.node_id,
        "parent_id": None if parent_deleted else draft.parent_id,
        "created_at": draft.created_at.isoformat() + "Z",
        "updated_at": draft.updated_at.isoformat() + "Z",
        **settings_for_form(draft, current_user, node=node, parent=parent),
    }
    if parent_deleted:
        response_data["parent_deleted"] = True
        response_data["warning"] = (
            "Original parent was deleted; this draft is now top-level."
        )

    if form is not None:
        response_data["version"] = draft_forms.version(draft)

    # An edit draft last saved before the entry changed (#761: a checkbox
    # ticked on the thread page, an edit on another device). Loaded in place
    # of the entry's text, its Save would put the older text over the newer
    # one; the iPhone shows the entry's text and offers the draft instead.
    # Any change to the entry counts (updated_at), so none is missed.
    older = None
    if node_id and _older_than_entry(draft, node):
        response_data["older_than_entry"] = True
        response_data["entry_updated_at"] = node.updated_at.isoformat() + "Z"
    elif form is not None:
        older = draft_forms.older_draft(
            draft_forms.for_opening(_input_drafts(node_id, parent_id).filter(
                _no_session_in_progress_clause()), form),
            draft, node and (node.get_content() or ""))
    elif node_id:
        # The person typed in the entry's text after such a draft was
        # offered: that typing is the newest draft (above, as every client
        # gets it), and the older edit is kept beside it (save_draft) until
        # they use or discard it.
        older = _kept_older_edit(node, draft)
    if older is not None:
        response_data["older_draft"] = _offered(older, form, node, parent)
        if node_id:
            response_data["entry_updated_at"] = node.updated_at.isoformat() + "Z"

    # Include streaming session info so frontend can trigger recovery
    if draft.session_id:
        response_data["session_id"] = draft.session_id
        stored_count = NodeTranscriptChunk.query.filter_by(
            session_id=draft.session_id,
            status='stored'
        ).count()
        response_data["has_stored_chunks"] = stored_count > 0

    if form is None:
        draft_forms.hand_over(
            _input_drafts(node_id, parent_id).filter(
                _no_session_in_progress_clause()), draft, older)
    return jsonify(response_data), 200


@drafts_bp.route("/interrupted", methods=["GET"])
@login_required
def get_interrupted_drafts():
    """
    Find streaming drafts that were interrupted (e.g. page refresh mid-recording).

    Returns drafts where:
    - streaming_status is 'recording' (never finalized)
    - session_id is set
    - llm_node_id is NULL (not already processed)
    - Has at least one stored or completed chunk
    - is not live: no tab has shown a sign of life within the liveness
      window (#320) — a recording still running elsewhere is not
      interrupted, and recovering or resuming it here would end it there

    Returns the most recent interrupted draft regardless of parent context,
    so recovery works from any entry point (Reflect, Orient, Log resume).
    """
    query = Draft.query.filter(
        Draft.user_id == current_user.id,
        Draft.session_id.isnot(None),
        Draft.streaming_status == 'recording',
        Draft.llm_node_id.is_(None),
        not_live_clause(),
    )

    drafts = query.order_by(Draft.updated_at.desc()).all()
    # Before the free period starts (#849) only the first reflection's.
    from backend.utils.subscriptions import in_first_reflection
    from backend.utils.free_period import before_start
    if before_start(current_user):
        drafts = [d for d in drafts
                  if in_first_reflection(current_user, d.parent_id)]

    # Resolve all referenced parent_ids in one query so we can apply the
    # plan §17 rules without N+1 lookups.
    parent_ids = {d.parent_id for d in drafts if d.parent_id is not None}
    deleted_parent_ids = set()
    if parent_ids:
        deleted_parent_ids = {
            row.id for row in
            Node.query.filter(
                Node.id.in_(parent_ids),
                Node.deleted_at.isnot(None),
            ).with_entities(Node.id).all()
        }

    # Same lookup for node_id (editing target). Drafts whose edit target
    # is gone get omitted entirely.
    node_ids = {d.node_id for d in drafts if d.node_id is not None}
    deleted_node_ids = set()
    if node_ids:
        deleted_node_ids = {
            row.id for row in
            Node.query.filter(
                Node.id.in_(node_ids),
                Node.deleted_at.isnot(None),
            ).with_entities(Node.id).all()
        }

    results = []
    for draft in drafts:
        # Plan §17: omit drafts whose edit target is soft-deleted.
        if draft.node_id and draft.node_id in deleted_node_ids:
            continue

        chunk_count = NodeTranscriptChunk.query.filter_by(
            session_id=draft.session_id,
        ).count()
        if chunk_count == 0:
            continue

        stored_count = NodeTranscriptChunk.query.filter_by(
            session_id=draft.session_id,
            status='stored',
        ).count()

        # Plan §17: drafts with a soft-deleted parent_id surface with
        # parent_id null + a warning, so the user's in-progress writing
        # isn't lost.
        parent_deleted = (
            draft.parent_id is not None
            and draft.parent_id in deleted_parent_ids
        )
        entry = {
            "id": draft.id,
            "session_id": draft.session_id,
            "parent_id": None if parent_deleted else draft.parent_id,
            "label": draft.label,
            "content": draft.get_content(),
            "chunk_count": chunk_count,
            "has_stored_chunks": stored_count > 0,
            "streaming_mime_type": draft.streaming_mime_type,
            "created_at": draft.created_at.isoformat() + "Z",
            "updated_at": draft.updated_at.isoformat() + "Z",
        }
        if parent_deleted:
            entry["parent_deleted"] = True
            entry["warning"] = (
                "Original parent was deleted; this draft is now top-level."
            )
        results.append(entry)

    return jsonify(results), 200


@drafts_bp.route("/", methods=["POST"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@login_required
def save_draft():
    """
    Create or update a draft for the current user.
    Body:
      - content: The draft content (required)
      - node_id: If editing an existing node (optional)
      - parent_id: If creating a new node under a parent (optional)
      - privacy_level, ai_usage: What the person chose by hand in the form
        (optional). Left out, the draft keeps what it has unless that is more
        open than the form's own start; null clears it (utils/draft_settings).
      - form_key, revision, continues, session_id: The form that saves, and
        what it knows (optional, utils/draft_forms). The answer then has the
        draft's ``version``.
      - user_id: Whose text it is (optional). An app keeps a text it could
        not save, and somebody else can be signed in by then: 403.

    If a draft already exists for this context, it will be updated; from a
    form that names itself only its own draft, or the one it continues.
    Drafts are private - only the owner can access them.
    """
    data = request.get_json() or {}
    form = draft_forms.of_body(data)
    if data.get("user_id") not in (None, current_user.id):
        return jsonify({"error": "This text belongs to another account."}), 403
    content = data.get("content", "")
    settings, invalid = chosen_settings(data)
    if invalid:
        return jsonify({"error": invalid}), 400
    node_id = data.get("node_id")
    parent_id = data.get("parent_id")
    node = parent = None
    # An edit form's base: the entry's text it was opened on (see
    # Draft.base_content). Only for edits; anything but text is ignored.
    base = data.get("base_content") if node_id else None
    if not isinstance(base, str):
        base = None

    # Validate node_id if provided - user must own the node OR be LLM
    # requester (parent node owner); any other node answers 404.
    if node_id:
        node, err = _editable_node(node_id)
        if err is not None:
            return err
        # Soft-deleted edit target — match the create endpoint's 410
        # so the frontend can treat parent/edit-target deletions
        # uniformly (clear local state, surface a warning).
        if node.deleted_at is not None:
            return jsonify({"error": "Node has been deleted"}), 410

    # Validate parent_id if provided - the user must be able to see the
    # parent (404 like a missing one otherwise), as when creating a node.
    if parent_id:
        err = _parent_error(parent_id)
        if err is not None:
            return err
        parent = Node.query.get(int(parent_id))
        if parent.deleted_at is not None:
            return jsonify({"error": "Parent node has been deleted"}), 410

    # The newest input draft, as GET restores it, but never a session in
    # progress (#320): a second tab's autosave would overwrite its
    # transcript. Typing next to one goes to a plain draft of its own,
    # which is then the newest.
    rows = _input_drafts(node_id, parent_id).filter(
        _no_session_in_progress_clause())
    draft = draft_forms.save(
        rows, form, content, settings, base, current_user, node=node,
        parent=parent, unnamed=lambda: draft_forms.unnamed_row(
            rows, content, _unnamed_draft(rows, node, base)))
    is_new = draft.id is None
    answer = _saved(draft, form)
    if form and is_new:
        draft_forms.keep_latest(rows, form)
    return answer


def _unnamed_draft(rows, node, base):
    """The typed draft a save goes into when the client doesn't name its
    form, or None (a new one): the newest of *rows* without a key. What it was
    not given, or before another one, has a key (draft_forms.hand_over).

    An edit draft: the row written on this form's text (_row_for_base).
    Another row is never overwritten: it may hold typing the person has not
    seen yet (#799 review). From a client that sends no base: the newest row,
    unless it is older than the entry (#761, #766: the typing on the newer
    text gets a row of its own and the older edit is kept)."""
    draft = rows.filter(
        Draft.form_key.is_(None), Draft.session_id.is_(None)).first()
    if draft is None or node is None:
        return draft
    if base is not None:
        return _row_for_base(node, base)
    return None if _older_than_entry(draft, node) else draft


def _saved(draft, form):
    """Commit a save; its answer."""
    db.session.commit()

    # Refresh to get the updated timestamp from database
    db.session.refresh(draft)

    saved = {
        "id": draft.id,
        "content": draft.get_content(),
        "node_id": draft.node_id,
        "parent_id": draft.parent_id,
        "created_at": draft.created_at.isoformat() + "Z",
        "updated_at": draft.updated_at.isoformat() + "Z"
    }
    if form is not None:
        saved["version"] = draft_forms.version(draft)
    return jsonify(saved), 200


@drafts_bp.route("/", methods=["DELETE"])
@login_required
def delete_draft():
    """
    Delete a draft for the current user.
    Query params:
      - node_id: If editing an existing node (optional)
      - parent_id: If creating a new node under a parent (optional)
      - draft_id: Only these drafts of the context (optional, may repeat;
        an older edit the person discards, #766; the rows an edit form
        showed, after its Save, #799 review)
      - form_key, revision, shown, session_id: The form that sent or
        discarded its text (optional, utils/draft_forms): its own draft goes,
        and what it has shown, not a text that was changed since. draft_id is
        not read then.
      - entry_id: With form_key, after a Send of a new entry or a reply: the
        entry the text is now. A typed draft that is its beginning goes too.

    Called when user saves their work or explicitly discards the draft.
    Drafts are private - only the owner can delete them.
    """
    form = draft_forms.of_query(request.args)
    node_id = request.args.get("node_id", type=int)
    parent_id = request.args.get("parent_id", type=int)
    draft_ids = request.args.getlist("draft_id", type=int)

    # Validate node_id if provided - user must own the node OR be LLM
    # requester (parent node owner); any other node answers 404.
    if node_id:
        _node, err = _editable_node(node_id)
        if err is not None:
            return err

    # Every input draft of the context, not just the newest: after a send
    # or a discard none may come back. Never a proposal draft (deleting the
    # composing draft under a proposal node must not take the pending
    # proposal with it) nor a session in progress (#320), a dead one
    # included (see _dead_session_clause).
    query = _input_drafts(node_id, parent_id).filter(
        _no_session_in_progress_clause())
    if form is not None:
        sent = None if node_id else draft_forms.sent_text(
            request.args, current_user.id)
        if not draft_forms.delete(query, form, sent):
            return jsonify({"error": "No draft found"}), 404
        return jsonify({"message": "Draft deleted"}), 200
    # A draft with a key was never given to this client, or changed since, or
    # isn't what it was given last (draft_forms.hand_over).
    query = query.filter(Draft.form_key.is_(None))
    if draft_ids:
        query = query.filter(Draft.id.in_(draft_ids))
    drafts = query.all()

    if not drafts:
        return jsonify({"error": "No draft found"}), 404

    for draft in drafts:
        draft_forms.remove(draft_forms.seen(draft))
    db.session.commit()

    return jsonify({"message": "Draft deleted"}), 200


@drafts_bp.route("/streaming/<session_id>/discard", methods=["DELETE"])
@login_required
def discard_streaming_draft(session_id):
    """
    Discard an interrupted streaming draft and its audio chunks.

    Deletes the draft, its NodeTranscriptChunk records, and audio files. A
    text that a form has made of it since stays as a typed draft, unless that
    form is the one that discards (form_key and revision in the query,
    utils/draft_forms).
    """
    import shutil

    form = draft_forms.of_query(request.args)
    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id,
    ).first()

    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404

    # Delete chunk records
    NodeTranscriptChunk.query.filter_by(session_id=session_id).delete()

    # Delete audio files
    audio_dir = _session_dir(draft.user_id, draft.session_id)
    if audio_dir.exists():
        shutil.rmtree(audio_dir)

    draft_id = draft.id
    draft_forms.end_recording(session_id, current_user.id, form)
    db.session.commit()

    current_app.logger.info(
        f"Discarded interrupted draft {draft_id} (session {session_id})"
    )

    return jsonify({"message": "Draft discarded"}), 200


# =============================================================================
# Streaming Transcription Endpoints (Draft-based)
# =============================================================================

def _cleanup_stale_drafts(user_id):
    """Delete streaming drafts already processed by the server-side LLM chain.

    When Reflect/Orient workflows complete, the transcript is saved as a node
    and llm_node_id is set on the draft. The draft only lingers for the SSE
    all_complete event — after that it's safe to delete.
    """
    stale_drafts = Draft.query.filter(
        Draft.user_id == user_id,
        Draft.session_id.isnot(None),
        # streaming_warning: saved as a node with the reply skipped (#341)
        db.or_(Draft.llm_node_id.isnot(None),
               Draft.streaming_warning.isnot(None)),
    ).all()

    deleted = 0
    for draft in stale_drafts:
        try:
            audio_dir = _session_dir(user_id, draft.session_id)
        except ValueError:
            continue
        if audio_dir.exists():
            current_app.logger.warning(
                f"Draft {draft.id} (session {draft.session_id}) was "
                f"saved as a node (llm_node_id={draft.llm_node_id}) but "
                f"audio files were not moved: {list(audio_dir.iterdir())}"
            )
            continue
        db.session.delete(draft)
        deleted += 1

    if deleted:
        db.session.commit()
        current_app.logger.info(
            f"Cleaned up {deleted} stale drafts for user {user_id}"
        )


@drafts_bp.route("/streaming/init", methods=["POST"])
@login_required
@require_spend_headroom
def init_streaming():
    """
    Initialize a streaming transcription session.

    Creates a Draft record to store the streaming session and transcript.
    NO node is created until the user explicitly saves.

    A capped user gets 402 here, before the frontend opens the mic (#341).
    Resuming an interrupted session never calls init, and a session that
    holds audio is never refused more audio for quiet time or the cap
    (utils/recording_limits.audio_refusal).

    429 ``too_many_recordings`` and no draft while the account holds
    MAX_OPEN_RECORDINGS open recordings, counted under the account's lock
    right before the draft is inserted (utils/recording_limits). A
    recording accepted here is transcribed to its end, within the limits
    on one recording.

    A Voice recording (label "Voice") where AI may not read gets 403
    ``{"error", "code": "ai_usage_none", "scope"}`` and no draft, so the
    mic never opens: a fresh thread when the account's Default AI usage
    or the ai_usage sent is 'none', a continued one (parent_id) when the
    thread is not AI-readable (voice_turn_refusal). Voice mode exists to
    get a reply, and that reply would send the recording to a model. A
    Voice recording that continues a thread already too long for another
    reply gets 409 ``{"error", "code": "thread_too_long"}`` and no draft
    (#648); a dictation (no label) records there as before.

    Any other recording (a dictation) whose ai_usage is not 'chat' or
    'train' gets the same 403, with ``"scope": "entry"`` (#665): its
    audio would be sent to the provider to be transcribed.

    A Voice recording continuing a thread where a change the AI proposed
    waits for the user's approval gets 409 ``{"error", "code":
    "approval_pending", "pending": <count>}`` and no draft
    (utils/tool_approvals.waiting_in_thread). When both apply, the
    waiting change answers first: it needs a decision before anything
    else, and the thread's length is asked once it is decided.

    400 for a label a recording doesn't carry (_RECORDING_LABELS), 410
    for a parent that has been deleted.

    Request body:
    {
        "parent_id": 123,  // optional - parent node for the eventual node
        "privacy_level": "private",  // optional
        "ai_usage": "none",  // optional
        "label": "Voice",  // optional
        "device_key": "...",  // optional - the recording device (#388)
    }

    Returns: { "session_id": "uuid", "draft_id": 456 }
    """
    _cleanup_stale_drafts(current_user.id)

    data = request.get_json() or {}

    label = data.get("label")  # 'Voice', or none (_RECORDING_LABELS)
    err = _recording_label_error(label)
    if err is not None:
        return err
    # The recording device's key (utils/recording_device): none from a
    # client older than #388.
    device_key = data.get("device_key")
    if device_key is not None and not valid_device_key(device_key):
        return jsonify({"error": "Invalid device_key"}), 400
    parent_id = data.get("parent_id")
    err = _live_parent_error(parent_id)
    if err is not None:
        return err
    privacy_level = data.get("privacy_level", "private")
    ai_usage = data.get("ai_usage", "none")
    from backend.utils.privacy import validate_privacy_level
    if not validate_privacy_level(privacy_level):
        return jsonify({"error": f"Invalid privacy_level: {privacy_level}"}), 400
    # A recording under a shared node is read by the thread's audience
    # (Circles), as a typed reply is.
    if parent_id:
        from backend.utils import circles as cz
        parent = Node.query.get(int(parent_id))
        if cz.reply_requires_circles(parent, privacy_level,
                                     current_user.id):
            privacy_level = "circles"
        # In someone else's shared thread, wherever the parent sits in it,
        # never Everyone: refused before the session (and the mic) starts.
        refused = cz.new_reply_refusal(parent, privacy_level, current_user)
        if refused is not None:
            return refused
    # Payments on (#438): no transcription without the paid set, dictation
    # included, so the mic never opens for a recording nobody would turn
    # into text. Typing works as before.
    from backend.utils.subscriptions import refuse_billed_call
    # The first reflection of an account whose free period has not
    # started is open, within its limit (#849; the request gate asked).
    refused = refuse_billed_call(
        current_user, "reply" if label == "Voice" else "transcribe",
        thread_id=parent_id)
    if refused is not None:
        return refused
    if label == "Voice":
        parent = Node.query.get(int(parent_id)) if parent_id else None
        refused = voice_turn_refusal(
            current_user, parent, None if parent else ai_usage)
        if refused is not None:
            return ai_usage_refused_response(refused)
        # A change the AI proposed in this thread waits for the user's
        # approval: no Voice turn continues it until they decide (Peter,
        # 2026-11-12). Dictation and Text mode are not affected. Asked
        # before the thread's length: the change needs a decision first,
        # and the Voice screen opens its dialog on this 409.
        from backend.utils.tool_approvals import (
            approval_pending_response, waiting_in_thread,
        )
        waiting = waiting_in_thread(current_user.id, parent)
        if waiting:
            return approval_pending_response(waiting)
        # A thread already too long for another reply (#648): 409
        # ``code: thread_too_long`` and no draft, so the mic never opens.
        if parent is not None:
            from backend.utils.thread_size import (
                thread_length_refusal, thread_too_long_response,
            )
            too_long = thread_length_refusal(parent, current_user.id,
                                             user=current_user)
            if too_long is not None:
                return thread_too_long_response(too_long)
    else:
        # A dictation (#665): its text comes from sending the audio to the
        # provider, so an entry set to None is refused here, before any
        # draft or chunk folder exists. Voice keeps its own rule above.
        from backend.utils.recording_ai_usage import (
            recording_refused_response,
        )
        refused = recording_refused_response(ai_usage, current_user)
        if refused is not None:
            return refused

    # Generate session ID
    session_id = str(uuid.uuid4())

    # Check if a draft already exists for this parent_id context
    # If so, we'll use a new session but keep the draft context separate
    # For streaming, we always create a new draft with session_id
    draft = Draft(
        user_id=current_user.id,
        parent_id=parent_id,
        session_id=session_id,
        streaming_status="recording",
        streaming_total_chunks=None,
        streaming_completed_chunks=0,
        label=label,
        privacy_level=privacy_level,
        ai_usage=ai_usage,
        streaming_heartbeat_at=datetime.utcnow(),
        streaming_device_key=device_key,
        form_key=draft_forms.APART,
    )
    draft.set_content("")  # Will be populated as chunks are transcribed
    # Counted under the account's lock right before the insert, so two
    # starts at once cannot both pass (utils/recording_limits).
    from backend.utils.recording_limits import recording_start_refusal
    refused = recording_start_refusal(current_user.id, new=True,
                                      usage=True)
    if refused is not None:
        return refused
    db.session.add(draft)
    db.session.commit()

    # Create directory for chunk storage
    chunk_dir = _session_dir(current_user.id, session_id)
    chunk_dir.mkdir(parents=True, exist_ok=True)

    current_app.logger.info(
        f"Initialized streaming session {session_id} for draft {draft.id} "
        f"(user: {current_user.id})"
    )

    return jsonify({
        "session_id": session_id,
        "draft_id": draft.id,
        "sse_url": f"/api/sse/drafts/{session_id}/transcription-stream"
    }), 201


@drafts_bp.route("/streaming/<session_id>/claim", methods=["POST"])
@login_required
def claim_streaming(session_id):
    """
    This device continues an interrupted recording ("Continue recording",
    #388). Its key becomes the session's writer: the device that recorded
    the session before gets 409 session_taken_over on its next chunk,
    finalize or transcription stream, instead of recording into it too.
    The claim stamps the session alive (#320), so it is no longer offered
    for recovery elsewhere.

    409 session_live while another device or tab is recording the session,
    400 session_not_active once it is no longer recording, 404
    session_not_found. The same device may claim again (a retried claim).
    A session without audio past EMPTY_SESSION_EXPIRES_AFTER (or
    released), and one with audio inactive for a day, are continued only
    past the checks of a start (utils/recording_limits.audio_refusal).

    Request body: { "device_key": "..." }

    Returns: { "session_id", "draft_id", "next_chunk_index" }:
    next_chunk_index is one past the highest chunk the server has. The
    continuing recorder numbers from there, not from the listed
    chunk_count: a hole left by a failed upload makes the count too small,
    and a chunk stored since the listing makes it stale; either way its
    first chunk would reuse an index and be dropped as a duplicate.
    """
    data = request.get_json(silent=True) or {}
    device_key = data.get("device_key")
    if not valid_device_key(device_key):
        return jsonify({"error": "Missing or invalid device_key"}), 400

    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id,
    ).first()
    if not draft:
        return jsonify({
            "error": "Streaming session not found",
            "code": "session_not_found",
        }), 404
    draft_id = draft.id

    # A recording without audio whose time ran out, or one inactive for a
    # day, is continued only past the checks of a start
    # (utils/recording_limits.audio_refusal). Before the row lock below:
    # the account's lock is always taken first, as a chunk upload does.
    from backend.utils.recording_limits import audio_refusal
    refused = audio_refusal(draft)
    if refused is not None:
        return refused

    # Locked: a keyed chunk upload being stored now finishes first, so the
    # count below includes it (recording_device.is_taken_over_locked). The
    # row is read again under the lock.
    try:
        lock_writer_key(draft_id)
    except SessionBusy:
        return session_busy_response()
    db.session.refresh(draft)
    if draft.streaming_status != "recording":
        return jsonify({
            "error": "This recording has already ended.",
            "code": "session_not_active",
        }), 400
    if session_is_live(draft) and draft.streaming_device_key != device_key:
        return jsonify({
            "error": ("This recording is still in progress in another tab "
                      "or on another device."),
            "code": "session_live",
        }), 409

    highest = db.session.query(
        db.func.max(NodeTranscriptChunk.chunk_index)
    ).filter(NodeTranscriptChunk.session_id == session_id).scalar()
    next_chunk_index = 0 if highest is None else highest + 1

    claim_session(draft, device_key)
    db.session.commit()

    current_app.logger.info(
        f"Streaming session {session_id} claimed "
        f"(user: {current_user.id}, next chunk: {next_chunk_index})"
    )

    return jsonify({
        "session_id": session_id,
        "draft_id": draft_id,
        "next_chunk_index": next_chunk_index,
    }), 200


def _discard_staged(staged):
    """Remove the encrypted files an upload staged and will not use."""
    for encrypted, _final in staged:
        pathlib.Path(encrypted).unlink(missing_ok=True)


def _move_staged(staged):
    """Move an upload's staged files into place, in order (the init segment
    before the chunk); returns the last one's final path."""
    final = None
    for encrypted, final in staged:
        os.replace(encrypted, final)
    return final


def _queue_stored_chunks(session_id, chunks):
    """Queue *chunks* (rows read as 'stored') for transcription, each
    chunk claimed before it is queued
    (utils/audio_storage.claim_and_queue_chunks). Returns the task ids
    (none when another request took them all)."""
    from backend.tasks.streaming_transcription import transcribe_chunk_batch
    from backend.utils.audio_storage import claim_and_queue_chunks
    return claim_and_queue_chunks(session_id, chunks, transcribe_chunk_batch)


def _chunk_already_uploaded(chunk_index, chunk):
    return jsonify({
        "message": "Chunk already uploaded",
        "chunk_index": chunk_index,
        "status": chunk.status
    }), 200


# Answers for a chunk past the limits on one recording
# (utils/recording_limits); audio accepted before stays.
_CHUNK_TOO_LARGE = (
    {"error": "This part of the recording is larger than Loore accepts.",
     "code": "chunk_too_large"}, 413)
_CHUNK_INDEX_OUT_OF_RANGE = (
    {"error": LONGEST_RECORDING_TEXT,
     "code": "chunk_index_out_of_range"}, 400)
# A chunk past the count a finalizing recording announced: not the bound,
# so a code of its own.
_CHUNK_NOT_ANNOUNCED = (
    {"error": NOT_ANNOUNCED_TEXT, "code": "chunk_not_announced"}, 400)
_RECORDING_TOO_LARGE = (
    {"error": ("This recording is larger than Loore accepts. Everything "
               "before this part is saved."),
     "code": "recording_too_large"}, 413)


def _limit_response(answer):
    body, status = answer
    return jsonify(body), status


def _recording_size_error(chunk_dir, chunk_index, size):
    """The answer when *size* more bytes would take a recording past the
    bytes one recording may store, else None. A re-sent chunk replaces its
    earlier copy, which is not counted (utils/recording_limits)."""
    from backend.utils import recording_limits as limits
    replaced = {f"chunk_{chunk_index:04d}{ext}{enc}"
                for ext in (".webm", ".mp4") for enc in ("", ".enc")}
    if (limits.stored_bytes(chunk_dir, replaced) + size
            > limits.MAX_STREAMING_SESSION_BYTES):
        return _limit_response(_RECORDING_TOO_LARGE)
    return None


def _stored_chunk_size_error(upload_path, chunk_dir, chunk_index):
    """The answer for a stored upload that is larger than a chunk may be,
    or that would take its recording past the bytes one recording may
    store; None when it fits. The quick check before the chunk is
    encrypted; the recording's bytes are checked again under the draft
    row's lock, right before its files are moved into place
    (_staged_size_error)."""
    from backend.utils import recording_limits as limits
    size = upload_path.stat().st_size
    if size > limits.MAX_STREAMING_CHUNK_BYTES:
        return _limit_response(_CHUNK_TOO_LARGE)
    return _recording_size_error(chunk_dir, chunk_index, size)


def _staged_size_error(staged, chunk_dir, chunk_index):
    """_recording_size_error for the files an upload staged (the chunk, and
    its init segment when it carries one). Asked under the draft row's
    lock, which every chunk of the recording takes before its files are
    moved into place, so the chunks of one recording are counted one after
    the other."""
    size = 0
    for encrypted, _final in staged:
        size += pathlib.Path(encrypted).stat().st_size
    return _recording_size_error(chunk_dir, chunk_index, size)


@drafts_bp.route("/streaming/<session_id>/audio-chunk", methods=["POST"])
@body_limit(MAX_STREAMING_CHUNK_BYTES + FORM_OVERHEAD_BYTES)
@login_required
def upload_streaming_chunk(session_id):
    """
    Upload an audio chunk for streaming transcription.

    Receives an audio chunk, stores it, and queues it for transcription.
    When transcription completes, the text is appended to the draft content.

    Expects multipart/form-data with:
    - chunk: audio file blob
    - chunk_index: integer (0-based)
    - mime_type: optional, family-only or codec-qualified MIME of the
      chunk (e.g. 'audio/webm', 'audio/mp4;codecs=mp4a.40.2'). Defaults
      to 'audio/webm' for backward compatibility with pre-MP4 frontends.
    - device_key: optional, the recording device's key (#388); 409
      session_taken_over when another device continued the session.

    Limits on one recording (utils/recording_limits; a recording of four
    hours reaches MAX_STREAMING_CHUNKS, and the apps then stop and finalize
    with the chunks taken): a chunk over MAX_STREAMING_CHUNK_BYTES gets 413
    ``chunk_too_large``, a chunk_index from MAX_STREAMING_CHUNKS on 400
    ``chunk_index_out_of_range`` (LONGEST_RECORDING_TEXT; below 0, 400
    "Invalid chunk_index"), and a chunk
    that would take the recording past MAX_STREAMING_SESSION_BYTES 413
    ``recording_too_large``. Nothing of it is stored; the chunks accepted
    before stay. A copy of a stored chunk is answered as before, and a
    re-sent chunk is not counted twice. A recording that holds audio is
    never refused a chunk for quiet time or the usage limit. The first
    chunk of a recording without audio past EMPTY_SESSION_EXPIRES_AFTER (or
    released) is a new start: 402 at the usage limit, 429 past the count;
    a recording with audio inactive for a day must fit under the count
    again (utils/recording_limits.audio_refusal). A recording's first
    audio is asked once more right before its row is stored, under the
    account's lock. Once finalizing, only
    the chunks it announced are taken (400 ``chunk_not_announced``, which
    the apps do not treat as the bound).

    Returns: { "chunk_index": 0, "task_id": "celery-task-id" }
    """
    from backend.utils import recording_limits
    # Larger than a chunk can be: refused before the body is read.
    if recording_limits.body_too_large(
            recording_limits.MAX_STREAMING_CHUNK_BYTES):
        return _limit_response(_CHUNK_TOO_LARGE)

    # Find the draft by session_id
    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id
    ).first()

    if not draft:
        # The codes tell the recorder the session is gone for good (e.g.
        # ended or discarded from another tab), so it stops recording
        # instead of retrying into it (#320).
        return jsonify({
            "error": "Streaming session not found",
            "code": "session_not_found",
        }), 404

    # Another device continued this recording (#388): this one stops
    # instead of uploading chunks under the indexes that device records.
    # Before the stamp, so it never makes the session look live.
    device_key = request_device_key()
    if is_taken_over(draft, device_key):
        return taken_over_response()

    if draft.streaming_status not in ["recording", "finalizing"]:
        return jsonify({
            "error": "Streaming session is not active",
            "code": "session_not_active",
        }), 400

    # A recording that holds audio takes more whatever the gap (#341); the
    # first audio of one without audio whose time ran out is a new start
    # (utils/recording_limits.audio_refusal).
    from backend.utils.recording_limits import audio_refusal
    refused = audio_refusal(draft)
    if refused is not None:
        return refused

    # A chunk is the recording tab's sign of life (#320) — unless the tab
    # already released the session: an upload still in flight when the
    # tab left must not make it live again.
    draft_id = draft.id
    stamp_session_alive(session_id, only_if_unreleased=True)
    db.session.commit()

    # Get form data
    if "chunk" not in request.files:
        return jsonify({"error": "Missing chunk file"}), 400

    chunk_file = request.files["chunk"]
    chunk_index = request.form.get("chunk_index")

    if chunk_index is None:
        return jsonify({"error": "Missing chunk_index"}), 400

    try:
        chunk_index = int(chunk_index)
    except ValueError:
        return jsonify({"error": "Invalid chunk_index"}), 400
    if chunk_index < 0:
        return jsonify({"error": "Invalid chunk_index"}), 400
    if chunk_index >= recording_limits.MAX_STREAMING_CHUNKS:
        return _limit_response(_CHUNK_INDEX_OUT_OF_RANGE)
    # Once finalizing, a recording takes only the chunks it announced.
    if (draft.streaming_status == "finalizing"
            and draft.streaming_total_chunks is not None
            and chunk_index >= draft.streaming_total_chunks):
        return _limit_response(_CHUNK_NOT_ANNOUNCED)

    # Normalize the chunk's mime to a family prefix; older frontends
    # without the field send WebM by definition.
    form_mime_family = _mime_family(
        request.form.get("mime_type", "audio/webm")
    )
    if form_mime_family not in ("audio/webm", "audio/mp4"):
        return jsonify({
            "error": f"Unsupported audio mime: {form_mime_family}",
        }), 400

    # On chunks past 0, the session mime is locked in by chunk 0. Reject
    # any chunk that disagrees — closes the resume-on-different-device
    # class of bug where a user could try to append fMP4 fragments to a
    # WebM session (or vice versa).
    if (chunk_index > 0
            and draft.streaming_mime_type
            and form_mime_family != draft.streaming_mime_type):
        return jsonify({
            "error": (
                f"Chunk mime {form_mime_family!r} does not match "
                f"session mime {draft.streaming_mime_type!r}"
            ),
            "code": "mime_mismatch",
        }), 400

    ext = ".mp4" if form_mime_family == "audio/mp4" else ".webm"

    # Save chunk to disk
    chunk_dir = _session_dir(current_user.id, draft.session_id)
    if not chunk_dir.exists():
        return jsonify({"error": "Streaming session directory not found"}), 404

    # A copy of a chunk that is already stored is a duplicate: a hidden
    # page sends every chunk by sendBeacon and by the normal upload (#88).
    # Answer it before touching the files (#371).
    existing_chunk = NodeTranscriptChunk.query.filter_by(
        session_id=session_id, chunk_index=chunk_index).first()
    if existing_chunk and existing_chunk.status != 'failed':
        return _chunk_already_uploaded(chunk_index, existing_chunk)

    chunk_filename = f"chunk_{chunk_index:04d}{ext}"
    chunk_path = chunk_dir / chunk_filename
    # Two copies can still arrive at once: each writes a file of its own,
    # which is encrypted and then moved into place, so neither reads or
    # deletes the other's half-written file. (Not "chunk_*": playback
    # lists those.)
    upload_path = chunk_dir / f"upload-{uuid.uuid4().hex}{ext}"
    chunk_file.save(upload_path)
    # Measured once stored: a request may carry no Content-Length.
    too_large = _stored_chunk_size_error(upload_path, chunk_dir, chunk_index)
    if too_large is not None:
        upload_path.unlink(missing_ok=True)
        return too_large

    # The files this upload puts in place, as (encrypted file under a name
    # of its own, final path): the init segment when the chunk carries one,
    # then the chunk. Encrypting needs a KMS call, so it happens here,
    # before the draft row is locked; the files are moved into place only
    # under the lock, once the chunk may still be stored (#388).
    staged = []
    session_mime = None

    # Chunk 0 carries the format's init segment — the bytes that every
    # later batch needs as a prefix to remain a valid file (WebM:
    # EBML/Segment/Tracks; fMP4: ftyp+moov). Extract and stage it now,
    # before the upload file is encrypted.
    #
    # Reject the upload if extraction fails: batch 1 (chunks 0..19) would
    # still succeed because chunk 0 carries its own header, but any batch
    # starting at chunk 20+ would fail silently for want of an init segment.
    # Better to surface the problem on the first chunk than silently lose
    # later audio.
    if chunk_index == 0:
        # Narrow to the failure modes that actually signal "bad browser
        # output": ValueError from the EBML/ISOBMFF walker and OSError
        # from the file write. Anything else (e.g. KMS outage in
        # encrypt_file) is not the client's fault and should propagate as
        # a 500 by the usual Flask error path rather than getting
        # misattributed to a parse failure the user can't do anything
        # about.
        try:
            staged_init = persist_init_segment(
                upload_path, chunk_dir, stage=True)
        except (ValueError, OSError) as exc:
            # A ValueError's message is the stream walker's own
            # (webm_utils: element names, offsets), never the audio, so it
            # stays in the log and the response; an OSError's text names
            # server paths, so it is replaced.
            detail = (str(exc) if isinstance(exc, ValueError)
                      else "the server could not store the recording")
            current_app.logger.exception(
                "Failed to extract init segment from chunk 0 of "
                "session %s: %s (%s)", session_id, describe_exception(exc), detail)
            try:
                upload_path.unlink()
            except OSError:
                pass
            # 400 Bad Request: the client sent bytes the server can't
            # parse. Not a server failure, so it shouldn't count in the
            # 5xx alert dashboards.
            return jsonify({
                "error": "Could not parse init segment from first chunk",
                "detail": detail,
                "code": "init_parse_failed",
            }), 400
        except Exception:
            upload_path.unlink(missing_ok=True)
            raise
        if staged_init:
            staged.append(staged_init)
        # Only persist the family mime AFTER successful init extraction —
        # if persist_init_segment raised, we don't want a half-committed
        # mime that'd survive a future early-commit refactor.
        session_mime = form_mime_family
    elif chunk_is_init_bearing(upload_path):
        # A chunk N>0 that carries its own stream header came from a
        # fresh MediaRecorder — the user resumed a recovered recording
        # (#124). Persist its init under an index-suffixed name so
        # transcription can split the batch into subsessions instead of
        # binary-concatenating incompatible streams (which silently
        # drops the pre-resume audio at remux).
        #
        # Unlike chunk 0 we do NOT reject the upload on extraction
        # failure: the chunk's audio is real and already streamed once —
        # rejecting would lose it outright, while keeping it preserves
        # at worst today's behavior for this subsession.
        try:
            staged_init = persist_init_segment(
                upload_path, chunk_dir, index=chunk_index, stage=True)
            if staged_init:
                staged.append(staged_init)
            current_app.logger.info(
                f"Session {session_id}: chunk {chunk_index} opens a new "
                f"subsession (resumed recording); init persisted"
            )
        except (ValueError, OSError) as exc:
            current_app.logger.exception(
                "Failed to extract subsession init from chunk %s of "
                "session %s: %s", chunk_index, session_id, describe_exception(exc))
        except Exception:
            upload_path.unlink(missing_ok=True)
            _discard_staged(staged)
            raise

    # Encrypt the audio chunk at rest
    try:
        staged.append(stage_encrypted_file(upload_path, chunk_path))
    except Exception:
        _discard_staged(staged)
        raise

    # The first audio of a recording (or audio that counts as a new start)
    # is asked again here: the check above ended with the stamp's commit,
    # before the body was read and the file encrypted, and what it counts
    # (the open recordings, the audio waiting for its transcript) is the
    # chunk rows. Asked now, the account's lock stays held through this
    # chunk's row and its commit below, so first chunks of several
    # recordings that arrive together are counted one after the other.
    # The account's lock comes before the draft row's, as in a claim. For
    # a recording that holds audio this asks nothing and takes no lock.
    refused = audio_refusal(draft)
    if refused is not None:
        _discard_staged(staged)
        return refused

    # A claim may have come in since the check above. From here to the
    # chunk's commit the draft row stays locked, so this chunk is stored
    # before a claim counts the chunks, or refused here, its files never
    # put in place (#388). Only quick steps until the commit: no KMS call
    # or other network wait (recording_device.lock_writer_key). A chunk
    # without a device key takes the lock too: the recording's bytes are
    # checked under it (below).
    try:
        taken_over = is_taken_over_locked(draft_id, device_key)
        if device_key is None:
            lock_writer_key(draft_id)
    except SessionBusy:
        _discard_staged(staged)
        return session_busy_response()
    if taken_over:
        _discard_staged(staged)
        return taken_over_response()

    # Create transcript chunk record (linked to session, not node)
    # Chunks are stored on disk first; transcription is batched every 20 chunks
    # (20 × 15s = 5min) for better Whisper quality.
    existing_chunk = NodeTranscriptChunk.query.filter_by(
        session_id=session_id,
        chunk_index=chunk_index
    ).first()
    if existing_chunk and existing_chunk.status != 'failed':
        # A copy that lost the race to a duplicate (#371): the stored one
        # stays, files included.
        _discard_staged(staged)
        return _chunk_already_uploaded(chunk_index, existing_chunk)

    # The recording's bytes, counted again under the lock with the chunks
    # moved into place since the check before encrypting.
    too_large = _staged_size_error(staged, chunk_dir, chunk_index)
    if too_large is not None:
        _discard_staged(staged)
        return too_large

    encrypted_path = _move_staged(staged)
    if session_mime:
        draft.streaming_mime_type = session_mime

    if existing_chunk:
        # Update existing chunk if it failed before
        existing_chunk.status = 'stored'
        existing_chunk.error = None
        db.session.commit()
        transcript_chunk = existing_chunk
    else:
        transcript_chunk = NodeTranscriptChunk(
            session_id=session_id,
            node_id=None,  # No node yet - this is draft-based
            chunk_index=chunk_index,
            status='stored'
        )
        db.session.add(transcript_chunk)
        try:
            db.session.commit()
        except IntegrityError:
            # The same chunk arrived twice at once: a hidden page sends
            # each chunk by sendBeacon and by the normal upload (#88).
            # The copy that lost the race is a duplicate, not a failure
            # (a 500 made the client retry after 2 s, delaying the voice
            # reply when the recording was stopped from the lock screen).
            db.session.rollback()
            existing_chunk = NodeTranscriptChunk.query.filter_by(
                session_id=session_id, chunk_index=chunk_index).first()
            if existing_chunk is None:
                raise
            return _chunk_already_uploaded(chunk_index, existing_chunk)

    # Check if we have enough stored chunks for a batch (20 × 15s = 5min)
    from backend.utils.recording_limits import BATCH_CHUNKS as BATCH_SIZE
    stored_chunks = NodeTranscriptChunk.query.filter_by(
        session_id=session_id,
        status='stored'
    ).order_by(NodeTranscriptChunk.chunk_index).all()

    task_id = None
    from backend.utils.recording_ai_usage import (
        draft_may_transcribe, mark_chunks_not_transcribed,
    )
    if len(stored_chunks) >= BATCH_SIZE and not draft_may_transcribe(draft):
        # No AI means no AI (#665): the entry this recording becomes no
        # longer lets AI read it (a Voice turn whose thread was set to
        # None meanwhile). The chunks stay stored with their audio and are
        # not queued for the provider.
        mark_chunks_not_transcribed(stored_chunks)
        db.session.commit()
        current_app.logger.info(
            "Session %s: %d chunk(s) not transcribed, AI usage is None",
            session_id, len(stored_chunks))
    elif len(stored_chunks) >= BATCH_SIZE:
        # Take the first BATCH_SIZE stored chunks and queue transcription;
        # a chunk another upload of this recording queued meanwhile is
        # left to that one (_queue_stored_chunks).
        batch = stored_chunks[:BATCH_SIZE]
        chunk_indices = [c.chunk_index for c in batch]
        task_ids = _queue_stored_chunks(session_id, batch)
        if task_ids:
            task_id = task_ids[0]
            current_app.logger.info(
                f"Queued batch transcription for session {session_id}, "
                f"chunks {chunk_indices}, task {task_id}"
            )

    # Count total chunks in DB for this session for debugging
    total_db_chunks = NodeTranscriptChunk.query.filter_by(
        session_id=session_id
    ).count()
    current_app.logger.info(
        f"Received audio chunk {chunk_index} for session {session_id}, "
        f"encrypted_path={encrypted_path}, "
        f"total_db_chunks={total_db_chunks}, "
        f"status=stored"
    )

    response = {
        "chunk_index": chunk_index,
        "status": "stored"
    }
    if task_id:
        response["task_id"] = task_id
        response["batch_queued"] = True
    return jsonify(response), 202


@drafts_bp.route("/streaming/<session_id>/finalize", methods=["POST"])
@login_required
def finalize_streaming(session_id):
    """
    Finalize streaming transcription.

    Called when the user stops recording. Marks the session as finalizing
    and waits for all chunks to complete transcription.

    400 for a label a recording doesn't carry (_RECORDING_LABELS), 410
    for a parent that has been deleted; the session stays as it was.
    409 session_taken_over when another device continued the session
    (#388): this device's total is not the session's.

    Request body:
    {
        "total_chunks": 5  // Total number of chunks sent
        "device_key": "..."  // optional, the recording device (#388)
        "label": "Voice",  // optional
        "parent_id": 123,  // optional, the thread a Voice turn continues
        "model": "..."  // optional, a new Voice thread's model; a turn
                        // that continues a thread runs on the thread's
                        // (voice_turn_model, #784)
    }

    Returns: { "message": "Finalization started", "draft_id": 123 }
    """
    # The body first: reading it can wait on the network, which must not
    # happen while the draft row is locked below (#388).
    data = request.get_json() or {}
    device_key = request_device_key()

    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id
    ).first()

    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404

    if is_taken_over(draft, device_key):
        return taken_over_response()

    if draft.streaming_status != "recording":
        return jsonify({"error": "Streaming session is not in recording state"}), 400

    total_chunks = data.get("total_chunks")
    label = data.get("label")  # 'Voice', or none (_RECORDING_LABELS)
    err = _recording_label_error(label)
    if err is not None:
        return err
    parent_id = data.get("parent_id")  # thread parent for LLM chain
    err = _live_parent_error(parent_id)
    if err is not None:
        return err
    model = data.get("model")  # LLM model for server-side generation
    # "glean": a fresh Voice session started from the Glean card (#435);
    # the thread's root is stamped when the chain creates it.
    entry = data.get("entry") if data.get("entry") == "glean" else None
    if label in ("Reflect", "Orient", "Voice"):
        # The reply's model (voice_turn_model, #784): a turn that continues
        # a thread runs on the thread's model, as a Text reply that names
        # none does, whatever model the client sent (both apps send the
        # account's); a new thread on the sent model, else the account's,
        # else DEFAULT. Also resolved when the client sent none: without
        # a model, should_chain is False for Voice and node creation falls
        # back to the frontend POST /voice path, which re-posts the
        # draft's titled content. The cache pre-warm and the reply both
        # get this model.
        parent_node = Node.query.get(parent_id) if parent_id else None
        model = voice_turn_model(parent_node, current_user, model)

    if total_chunks is None:
        return jsonify({"error": "Missing total_chunks"}), 400
    # A count no recording can have would keep the finalize task waiting
    # for chunks that never come (utils/recording_limits).
    from backend.utils.recording_limits import MAX_STREAMING_CHUNKS, int_in_range
    if int_in_range(total_chunks, 0, MAX_STREAMING_CHUNKS) is None:
        return jsonify({"error": "Invalid total_chunks"}), 400

    draft_id = draft.id
    # Locked from here to the commit, so a claim cannot slip in between the
    # check and the status change (#388).
    try:
        taken_over = is_taken_over_locked(draft_id, device_key)
    except SessionBusy:
        return session_busy_response()
    if taken_over:
        return taken_over_response()

    # Update draft with total chunks and status: only from 'recording', in
    # one UPDATE, so of two finalizes at once (a retry, or two devices) one
    # moves the session on and queues the task, and the other gets the
    # answer of a session already finalizing, as a later one would. Read
    # above, the status may have changed since.
    moved = Draft.query.filter(
        Draft.id == draft_id,
        Draft.streaming_status == "recording",
    ).update(
        {
            Draft.streaming_total_chunks: total_chunks,
            Draft.streaming_status: "finalizing",
        },
        synchronize_session=False,
    )
    db.session.commit()
    if not moved:
        return jsonify({"error": "Streaming session is not in recording state"}), 400

    # Queue finalization task
    from backend.tasks.streaming_transcription import finalize_draft_streaming

    task = finalize_draft_streaming.delay(
        session_id=session_id,
        total_chunks=total_chunks,
        label=label,
        user_id=current_user.id,
        parent_id=parent_id,
        model=model,
        # The reply placeholder is made in the task, outside this
        # request: hand it the app the user is talking from.
        client=request_client(),
        entry=entry,
    )

    # Log chunk status at time of finalize request
    existing_chunks = NodeTranscriptChunk.query.filter_by(session_id=session_id).all()
    chunk_summary = [(c.chunk_index, c.status) for c in existing_chunks]
    current_app.logger.info(
        f"Finalizing streaming session {session_id}, "
        f"total_chunks: {total_chunks}, task: {task.id}, "
        f"existing_chunks_in_db: {chunk_summary}"
    )

    return jsonify({
        "message": "Finalization started",
        "task_id": task.id,
        "draft_id": draft_id,
        "total_chunks": total_chunks
    }), 202


@drafts_bp.route("/streaming/<session_id>/transcribe-remaining", methods=["POST"])
@login_required
def transcribe_remaining(session_id):
    """
    Trigger transcription of all remaining stored (untranscribed) chunks.

    Used for:
    - On-access recovery: user opens a draft that has stored but untranscribed chunks
    - Finalize flow: transcribe whatever remains regardless of batch size

    Returns: { "task_id": "...", "chunk_count": N }
    """
    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id
    ).first()

    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404

    # A live session belongs to the tab recording it: its own batching
    # and finalize transcribe these chunks (#320).
    if session_is_live(draft):
        return jsonify({
            "error": "This recording is still in progress in another tab",
            "code": "session_live",
        }), 409

    # Find all stored (untranscribed) chunks
    stored_chunks = NodeTranscriptChunk.query.filter_by(
        session_id=session_id,
        status='stored'
    ).order_by(NodeTranscriptChunk.chunk_index).all()

    if not stored_chunks:
        return jsonify({
            "message": "No stored chunks to transcribe",
            "chunk_count": 0
        }), 200

    # No AI means no AI (#665): a recording whose entry may not be read by
    # AI keeps its stored audio, untranscribed; nothing is queued.
    from backend.utils.recording_ai_usage import (
        NOT_TRANSCRIBED_TEXT, draft_may_transcribe,
        mark_chunks_not_transcribed,
    )
    if not draft_may_transcribe(draft):
        mark_chunks_not_transcribed(stored_chunks)
        db.session.commit()
        return jsonify({
            "message": NOT_TRANSCRIBED_TEXT,
            "chunk_count": 0,
            "not_transcribed": len(stored_chunks),
        }), 200

    chunk_indices = [c.chunk_index for c in stored_chunks]

    # In batches of BATCH_CHUNKS, as the chunk route queues them; each
    # chunk moved to processing before it is queued, so two requests at
    # once (the web and the iPhone app opening the same draft) queue it
    # once.
    task_ids = _queue_stored_chunks(session_id, stored_chunks)
    if not task_ids:
        return jsonify({
            "message": "No stored chunks to transcribe",
            "chunk_count": 0
        }), 200

    current_app.logger.info(
        f"Triggered transcribe-remaining for session {session_id}, "
        f"chunks {chunk_indices}, tasks {task_ids}"
    )

    return jsonify({
        "task_id": task_ids[0],
        "task_ids": task_ids,
        "chunk_count": len(chunk_indices),
        "chunk_indices": chunk_indices
    }), 202


@drafts_bp.route("/streaming/<session_id>/status", methods=["GET"])
@login_required
def get_streaming_status(session_id):
    """
    Get the current streaming transcription status.

    Returns status of all chunks and overall transcription progress.
    """
    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id
    ).first()

    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404

    # Get all chunks
    chunks = NodeTranscriptChunk.query.filter_by(session_id=session_id).order_by(
        NodeTranscriptChunk.chunk_index
    ).all()

    chunk_statuses = [{
        "chunk_index": c.chunk_index,
        "status": c.status,
        "text": c.get_text() if c.status == 'completed' else None,
        "error": c.error if c.status == 'failed' else None
    } for c in chunks]

    completed_count = sum(1 for c in chunks if c.status == 'completed')
    failed_count = sum(1 for c in chunks if c.status == 'failed')
    pending_count = sum(1 for c in chunks if c.status in ('stored', 'processing', 'pending'))

    # Auto-complete interrupted recordings: if all chunks are done
    # (no pending/stored/processing) and the draft is still in 'recording'
    # state, the user refreshed mid-recording. Mark as completed so the
    # frontend recovery polling can finish. Never a live session: "no
    # chunk pending" is also true for a moment after every batch of a
    # recording that is still going, and completing it there ends the
    # recording in the tab that owns it (#320).
    live = session_is_live(draft)
    if (draft.streaming_status == 'recording'
            and not live
            and chunks and pending_count == 0):
        draft.streaming_status = 'completed'
        draft.streaming_completed_chunks = completed_count
        db.session.commit()

    status_data = {
        "session_id": session_id,
        "draft_id": draft.id,
        "streaming_status": draft.streaming_status,
        "streaming_mime_type": draft.streaming_mime_type,
        "total_chunks": draft.streaming_total_chunks,
        "completed_chunks": completed_count,
        "failed_chunks": failed_count,
        "chunks": chunk_statuses,
        "content": draft.get_content(),
        "live": live,
    }
    if draft.llm_node_id:
        status_data["llm_node_id"] = draft.llm_node_id
        user_node_id = draft_user_node_id(draft)
        if user_node_id:
            status_data["user_node_id"] = user_node_id
    # Same field the SSE all_complete event carries: the frontend's polling
    # fallback (iOS drops SSE when backgrounded) needs it too, or it treats
    # a skipped reply as "no server-side chain" and saves the entry again.
    if draft.streaming_warning:
        status_data["warning"] = draft.streaming_warning
        # A reply skipped for a refusal (#648, #651): Voice says it.
        from backend.utils.voice_refusals import skipped_reply_code
        code = skipped_reply_code(draft.streaming_warning)
        if code:
            status_data["warning_code"] = code
    return jsonify(status_data)


@drafts_bp.route("/streaming/<session_id>/settings", methods=["POST"])
@login_required
def save_recording_settings(session_id):
    """
    Keep what the person chooses in the form while they dictate, or before
    the text is in (A.245). The form has no text to save then, so the
    recording's own draft takes the choice, and has it when the text is taken
    up later, in this form or another one. The recording goes on: with AI
    usage None too, what is said is turned into text (draft_may_transcribe).

    Request body: {"privacy_level": "private", "ai_usage": "none"}. One left
    out, or null, stays as it is.

    Returns both as the draft has them now; 404 once the recording is an
    entry or was discarded.
    """
    data = request.get_json(silent=True)
    settings, invalid = (chosen_settings(data) if isinstance(data, dict)
                         else (None, "Invalid settings"))
    if invalid:
        return jsonify({"error": invalid}), 400
    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id,
    ).first()
    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404
    store_settings(
        draft, {field: value for field, value in settings.items()
                if value is not None}, current_user)
    db.session.commit()
    return jsonify({"privacy_level": draft.privacy_level,
                    "ai_usage": draft.ai_usage}), 200


@drafts_bp.route("/streaming/<session_id>/release", methods=["POST"])
@login_required
def release_streaming(session_id):
    """
    The recording tab is leaving (pagehide beacon, or its recorder
    unmounted mid-recording): the session stops being live now, so a
    reload offers recovery at once instead of after the liveness window
    (#320). A no-op unless the session is still 'recording'.

    A tab whose recording another device continued (#388) gets 409
    session_taken_over and releases nothing: the session is that
    device's, and released it would be offered for recovery while it
    records.
    """
    device_key = request_device_key()
    if device_key is not None:
        draft = Draft.query.filter_by(
            session_id=session_id,
            user_id=current_user.id,
        ).first()
        if draft is not None:
            try:
                taken_over = is_taken_over_locked(draft.id, device_key)
            except SessionBusy:
                return session_busy_response()
            if taken_over:
                return taken_over_response()
    released = release_session(session_id, current_user.id)
    db.session.commit()
    return jsonify({"released": bool(released)}), 200


# A form's Send for a recording whose session is over, and no entry of this
# press of Send is there: the text or a setting was changed after a lost
# answer, or the entry was deleted. The form lets go of the recording at
# RECORDING_CLOSED, and its next Send saves the text as a typed entry.
RECORDING_CLOSED = "recording_closed"
RECORDING_SAVED_ERROR = (
    "This recording is already saved as an entry, as it was when you first "
    "pressed Send. Press Send again to save this version as a new entry.")
RECORDING_GONE_ERROR = (
    "The recording of this text is no longer here. Press Send again to save "
    "the text as a new entry.")


def _recording_closed_response(session_id):
    saved = db.session.query(NodeTranscriptChunk.id).join(
        Node, Node.id == NodeTranscriptChunk.node_id).filter(
        NodeTranscriptChunk.session_id == session_id,
        Node.user_id == current_user.id,
        Node.deleted_at.is_(None)).first()
    return jsonify({
        "error": RECORDING_SAVED_ERROR if saved else RECORDING_GONE_ERROR,
        "code": RECORDING_CLOSED}), 409


def _finish_session_entry(session_id, node, data, send_key, root_id,
                          model_id=None):
    """After save-as-node (below) has committed the entry *node*: its
    audio, the draft's end and the automatic reply, then the route's
    answer. *root_id* is the prompt entry put above it, or None. A step
    that an earlier request of the same press of Send did is not done
    again (utils/send_once)."""
    from backend.utils.circles import audience_set_fields
    from backend.utils.node_split import split_chain_tip

    # Move the session's audio files and transcript chunk rows to the node
    send_once.hold(send_key)
    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id
    ).first()
    if draft is not None:
        sent = data.get("content", draft.get_content())
        move_session_audio_to_node(
            draft, node, current_app.logger, root=AUDIO_STORAGE_ROOT)

        # Delete the draft, unless a form has changed its text since
        draft_forms.end_recording(session_id, current_user.id,
                                  draft_forms.of_body(data), sent)
        db.session.commit()

        current_app.logger.info(
            f"Saved streaming session {session_id} as node {node.id}"
        )
        send_once.hold(send_key)

    tip_node = split_chain_tip(node)
    response = {
        "id": node.id,
        "user_node_id": node.id,
        "tip_id": tip_node.id,
        "content": node.get_content(),
        "parent_id": node.parent_id,
        "privacy_level": node.privacy_level,
        "ai_usage": node.ai_usage,
        "created_at": node.created_at.isoformat() + "Z",
        **audience_set_fields(node),
    }
    if root_id is not None:
        response["conversation_id"] = root_id
    if data.get("auto_generate"):
        response.update(send_once.reply_to_saved_entry(tip_node, model_id))
    return jsonify(response), 201


@drafts_bp.route("/streaming/<session_id>/save-as-node", methods=["POST"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@login_required
def save_streaming_as_node(session_id):
    """
    Save the streaming draft as a node.

    Creates a new node from the draft content and moves audio files
    from the drafts folder to the nodes folder.

    Request body:
    {
        "content": "optional edited content",  // If not provided, uses draft.content
        "agentic": false,        // parent the entry under a system node
                                 // carrying the textmode prompt: a new
                                 // thread's root (like POST /textmode/start)
                                 // or, under a parent with no agentic prompt
                                 // above it, one attached under the parent
                                 // (like POST /textmode/from-node); a no-op
                                 // inside an agentic thread, and for a
                                 // reply that joins a shared thread
                                 // (Circles), which stays directly under
                                 // the parent
        "auto_generate": false,  // create + enqueue an LLM reply after the
                                 // entry (spend cap honored, like /textmode/start)
        "model": "optional model id for auto_generate",
        "privacy_level": "private",  // optional: the form's settings when
        "ai_usage": "chat",          // it is saved; without them the
                                     // recording's own (older clients)
        "send_key": "a random key",  // optional: Send pressed again after a
        "parent_id": 123,            // lost answer gets the entry that is
                                     // there (docs/SEND-ONCE.md); the
                                     // parent is read for this alone, the
                                     // entry's is the recording's
        "form_key": "a random key",  // optional: a text that a form has
        "revision": 7                // changed since stays as a typed draft
                                     // (docs/DRAFTS.md)
    }

    Returns: The created node data. With the flags above it also carries
    `conversation_id` (the system node) and `llm_node_id` / `task_id` (the
    placeholder), or `spend_capped: true` when the cap skipped the reply.

    The flags exist so a recorded entry behaves like a typed one: Text mode
    is agentic, and before them a recording on the Write page produced a
    bare node with no system prompt and no reply (auto-generate was
    silently ignored), while the same words typed went through
    /textmode/start and got both.
    """
    data = request.get_json() or {}
    draft_forms.of_body(data)  # a malformed one: 400, before anything
    # Send pressed again after a lost answer: the entry is there already,
    # and the session may be gone.
    send_key, saved = send_once.begin(**send_once.recorded(data, session_id))
    if saved is not None:
        return _finish_session_entry(
            session_id, saved, data, send_key,
            send_once.agentic_root_id(saved, data.get("parent_id"))
            if data.get("agentic") else None,
            data.get("model"))

    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id
    ).first()

    if not draft:
        if send_key is not None:
            return _recording_closed_response(session_id)
        return jsonify({"error": "Streaming session not found"}), 404

    if draft.streaming_status not in ["completed", "finalizing"]:
        return jsonify({"error": "Streaming session is not complete"}), 400

    err = _parent_error(draft.parent_id)
    if err is not None:
        return err

    content = data.get("content", draft.get_content())
    agentic = bool(data.get("agentic", False))
    auto_generate = bool(data.get("auto_generate", False))
    model_id = data.get("model")

    # The entry takes the settings the form shows when it is saved: the
    # form sends them, and they can differ from the ones the recording
    # started with. A client that sends neither (an installed iPhone
    # build) gets the recording's, as before.
    privacy_level = draft.privacy_level or "private"
    ai_usage = draft.ai_usage or "none"
    form_settings = "privacy_level" in data or "ai_usage" in data
    if "privacy_level" in data:
        privacy_level = data["privacy_level"]
        if not validate_privacy_level(privacy_level):
            return jsonify(
                {"error": f"Invalid privacy_level: {privacy_level}"}), 400
    if "ai_usage" in data:
        ai_usage = data["ai_usage"]
        if not validate_ai_usage(ai_usage):
            return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400
    if form_settings and draft.parent_id and privacy_level != "public":
        # As for a typed entry (#228): replies under other people's
        # public posts are public; under a public node of the user's own
        # the entry takes the level the form sent (Peter, 2026-11-24).
        from backend.utils.public_reply_limits import (
            public_reply_required_refusal)
        err = public_reply_required_refusal(
            current_user.id, Node.query.get(draft.parent_id), privacy_level)
        if err is not None:
            return err
    # The same check as a typed reply (circles.new_reply_refusal), for the
    # level that would be stored, the form's (any level, Everyone
    # included) or the one the recording started with (the node may have
    # been shared since): under a shared node only "circles", and in
    # someone else's shared thread, wherever the parent sits in it, never
    # Everyone. Nothing is saved otherwise; the session stays.
    if draft.parent_id:
        from backend.utils import circles as cz
        refused = cz.new_reply_refusal(Node.query.get(draft.parent_id),
                                       privacy_level, current_user)
        if refused is not None:
            return refused

    # A day's public replies under other people's posts; the session
    # stays, so the entry can be saved later.
    from backend.utils.public_reply_limits import public_reply_refusal
    err = public_reply_refusal(
        current_user.id, draft.parent_id, privacy_level)
    if err is not None:
        return err

    # A public entry quotes only public nodes (Peter, 2026-11-12); the
    # session stays, so the text can be changed and saved again.
    if privacy_level == "public":
        from backend.utils.publish_quotes import publish_refusal
        refusal = publish_refusal(content, current_user.id)
        if refusal is not None:
            return refusal

    if (agentic or auto_generate) and ai_usage == "none":
        # Same contract as /textmode/start: an AI reply / agentic prompt
        # contradicts ai_usage 'none'. The frontend gates on this too.
        return ai_usage_refused_response()
    # A public (or circles) entry gets no automatic reply (Peter,
    # 2026-11-12): the entry is saved, the answer says why.
    from backend.utils.llm_nodes import auto_generate_refusal
    auto_off = (auto_generate_refusal(privacy_level=privacy_level)
                if auto_generate else None)
    if auto_off is not None:
        auto_generate = False
    if auto_generate:
        if not model_id:
            # Walks ancestry from the parent (if any) → user.preferred_model
            # → DEFAULT, same as /textmode/start and /nodes/<id>/llm.
            parent_node = Node.query.get(draft.parent_id) if draft.parent_id else None
            model_id = pick_model_for_generation(parent_node, current_user)
        if model_id not in current_app.config["SUPPORTED_MODELS"]:
            return jsonify({"error": f"Unsupported model: {model_id}"}), 400

    # The entry, under the node the recording replies to (or none: a new
    # thread). Circles: a recorded reply into a shared thread joins its
    # audience (the explicit act) and stays directly under the node, where
    # the thread's people read it, as a typed reply under a Glean does
    # (POST /textmode/from-node): no Text-mode prompt is attached between,
    # since a prompt node is never read by them.
    node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=draft.parent_id,
        node_type="user",
        privacy_level=privacy_level,
        ai_usage=ai_usage,
        transcription_status="completed",
        streaming_transcription=True,  # Mark as having chunked audio
        send_key=send_key,
    )
    joined = False
    if draft.parent_id is not None:
        from backend.utils import circles as cz
        joined = cz.join_reply(
            node, Node.query.get(draft.parent_id), current_user.id)

    # Agentic new thread: system node with the textmode prompt pinned,
    # mirroring textmode.start_conversation. The user's entry then hangs
    # under it so the thread is an agentic session (tools, profile, todo
    # context) from its first turn.
    system_node = None
    if agentic and draft.parent_id is not None and not joined:
        # A recorded reply inside an existing thread (the reply box under
        # a read reply, #323): the textmode prompt goes under the parent
        # when no agentic prompt sits above it, as POST /textmode/from-node
        # does for a typed reply; inside an agentic thread nothing is added,
        # nor under someone else's node (a plain reply there).
        from backend.utils.session_helpers import attach_agentic_prompt_under
        parent_node = Node.query.get(draft.parent_id)
        if parent_node is None:
            return jsonify({"error": "Parent node not found"}), 404
        # The prompt node is Public only for a Public message under a
        # Public parent of an account whose default is Public
        # (session_helpers.prompt_entry_privacy), as POST
        # /textmode/from-node sets it for a typed reply: under a parent
        # of another level it is given "private" (Peter, 2026-11-24: a
        # public reply recorded under one's own private Glean does not
        # publish its prompt entry).
        prompt_level = (
            privacy_level
            if (parent_node.privacy_level or "private") == privacy_level
            else "private")
        system_node = attach_agentic_prompt_under(
            parent_node, current_user.id, "textmode", prompt_level,
            ai_usage)
        if system_node is not None:
            node.parent_id = system_node.id
    elif agentic and draft.parent_id is None:
        # Public only for a Public entry of an account whose default is
        # Public (session_helpers.prompt_entry_privacy).
        from backend.utils.session_helpers import create_agentic_root
        system_node = create_agentic_root(
            current_user.id, "textmode", privacy_level, ai_usage)
        # Started from the Glean card (#435): every turn offers Glean.
        from backend.utils.glean import stamp_glean_entry
        stamp_glean_entry(system_node, current_user, data.get("entry"))
        node.parent_id = system_node.id

    from backend.utils.tokens import approximate_token_count
    node.set_content(content)
    node.token_count = approximate_token_count(content)
    if (privacy_level == "public" and draft.parent_id is None
            and (form_settings or system_node is not None)):
        # A public entry that starts a thread gets its permalink slug at
        # birth, as a typed one does (POST /nodes/, #228): a root (when
        # the form sent the settings), or the first entry under the
        # thread's prompt root: under a private root the public pages
        # list it as the top of its thread because it has the slug, and
        # under a public one the root's card shows it and links to it
        # (utils/public_threads).
        from backend.utils.slugs import generate_unique_public_slug
        node.public_slug = generate_unique_public_slug(
            current_user.id, content)
    db.session.add(node)
    db.session.flush()
    # A recorded reply that joined a shared thread quotes only nodes all
    # of the thread's people can read (Peter, 2026-11-12, as for a
    # public entry above); the session stays, so the text can be changed
    # and saved again.
    if node.privacy_level == "circles":
        from backend.utils.publish_quotes import circle_share_refusal
        refusal = circle_share_refusal(
            [(node, content, set(), None)], current_user.id)
        if refusal is not None:
            db.session.rollback()
            return refusal
    # Per-node cap: split very long transcripts into a serial chain
    # (audio stays on this head node). An LLM reply chains after the
    # tip so its context walk sees the whole transcript (as the Voice
    # path's _start_server_side_llm_chain does).
    from backend.utils.node_split import split_node_into_chain
    split_node_into_chain(node)
    db.session.commit()

    return _finish_session_entry(
        session_id, node, data, send_key,
        system_node.id if system_node is not None else None, model_id)
