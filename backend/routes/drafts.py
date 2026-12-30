from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from backend.utils.error_privacy import describe_exception
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import ObjectDeletedError
from backend.models import Draft, Node, NodeTranscriptChunk
from backend.extensions import db
from backend.utils import answer_recordings, draft_forms, send_once
from backend.utils.privacy import (
    can_user_edit_node, validate_ai_usage, validate_privacy_level,
)
from backend.utils.proposals import PROPOSAL_TOOLS
from backend.utils import call_recording
import io
import uuid
import pathlib
import os
from datetime import datetime
from typing import NamedTuple
from backend.utils import recording_finish, recording_pieces
from backend.utils.audio_storage import (
    is_storage_id, move_session_audio_to_node, storage_path,
)
from backend.utils.encryption import stage_encrypted_file
from backend.utils.client_platform import request_client
from backend.utils.draft_settings import (
    chosen_settings, only_where_stricter, recorded_for_form,
    settings_for_form, store_settings,
)
from backend.utils.live_call_closing import remembered_place
from backend.utils.recording_files import piece_name
from backend.utils.recording_finish import (
    announced_and_missing, text_left_behind,
)
from backend.utils.recording_limits import (
    FORM_OVERHEAD_BYTES, MAX_STREAMING_CHUNK_BYTES, recorded,
)
from backend.utils.request_size import LONG_TEXT_MAX_BODY_BYTES, body_limit
from backend.utils.recording_device import (
    SessionBusy, claim_session, is_taken_over, request_device_key,
    session_busy_response, taken_over_response, valid_device_key,
)
from backend.utils.llm_nodes import (
    ai_usage_refused_response, pick_model_for_generation, voice_turn_model,
    voice_turn_refusal,
)
from backend.utils.spend import require_spend_headroom
from backend.utils.webm_utils import (
    chunk_is_init_bearing, init_segment_name, persist_init_segment,
)
from backend.utils.streaming_session import (
    ALIVE_AGAIN_IN_SEC, keep_alive, not_live_clause, quiet_clause,
    release_session, session_is_live, session_is_quiet, stamp_session_alive,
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


def _recording_label_error(label, draft=None):
    """A 400 response unless *label* is one a recording may carry: one of
    these, that of an answer (utils/answer_recordings), or the one its
    *draft* has."""
    if label is None or label in _RECORDING_LABELS:
        return None
    if isinstance(label, str) and (
            (draft is not None and draft.label == label)
            or answer_recordings.may_record(current_user, label)):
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

    Never a proposal-pending draft (#158), the recording of an answer
    (utils/answer_recordings), or a recording the server chain already
    saved as a node (llm_node_id / streaming_warning). The last kind
    waits for its SSE all_complete, or, when the client polls
    /status instead (the iPhone app always does), for the next
    streaming/init's _cleanup_stale_drafts. Picked as "the" draft with no
    ordering, it took the typed text out of GET's sight, and a send
    deleted it in place of the typed draft, which then came back with the
    entry just sent.
    """
    query = Draft.query.filter_by(user_id=current_user.id)
    query = _exclude_proposal_drafts(query)
    query = query.filter(Draft.llm_node_id.is_(None),
                         Draft.streaming_warning.is_(None),
                         answer_recordings.not_answer_clause())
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
    (Draft.base_content): when that is no longer the entry's text, with
    its language marks (the web's form) or without (an older app's). This
    holds also when the form kept typing after the entry changed elsewhere,
    and after an edit Save was refused for a newer version: reopened, the
    form shows the entry as it is now and offers the draft instead of
    loading it, so its Save can't put the older text back. A draft saved
    by a client that doesn't send the base: when it was last saved before
    the entry changed (#761; any change to the entry counts)."""
    base = draft.get_base_content()
    if base is not None:
        return base not in (node.get_content() or "",
                            node.get_raw_content() or "")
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
        **_as_recording(draft),
    }
    if form is not None:
        older["version"] = draft_forms.version(draft)
        if node is not None:
            older["older_than_entry"] = _older_than_entry(draft, node)
    return older


def _as_recording(draft):
    """Which recording the text of *draft* is of, its settings (``recorded``),
    and the sentence shown with one made for pieces that came late; {} for a
    typed text."""
    if draft.session_id is None:
        return {}
    note = recording_pieces.notes_for(
        current_user.id, [draft.session_id]).get(draft.session_id)
    return {"session_id": draft.session_id,
            "recorded": recorded_for_form(draft, current_user),
            **({"recovered": True, "note": note} if note else {})}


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
    return db.and_(
        Draft.session_id.isnot(None),
        Draft.streaming_status.isnot(None),
        Draft.streaming_status == 'recording',
        not_live_clause(),
        ~_has_chunks_clause(),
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

    Returns the draft if found, or 404 if no draft exists. A place can have a
    text and a recording that nobody ended (#1027): the draft is the newer
    one, and the answer names the other one, a text as ``older_draft``, a
    recording as ``interrupted``. ``live_elsewhere``: a recording that
    another tab or device holds, also in the 404's body.
    ``privacy_level`` and ``ai_usage``: what the form takes over, null where
    nothing was chosen by hand (utils/draft_settings). ``recorded``, with a
    recording: what that has, never null.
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

    # A recording that is paused or still being sent on another device: the
    # form names it, and the person decides (_open_elsewhere).
    elsewhere = _on_offer(_open_elsewhere(query), node, parent)

    # A session another tab is recording right now is not a draft to
    # load here: this view would auto-recover it, which completes it
    # under the recording tab (#320). Nor a dead one: it holds no audio,
    # and nothing the form does would end it.
    query = query.filter(not_live_clause(), db.not_(_dead_session_clause()))
    if form is not None:
        query = draft_forms.for_opening(query, form)

    # A recording made for pieces that came late never hides a draft that is
    # there already. One that goes to nobody before the person takes it up
    # is offered by Voice's list only.
    late = recording_pieces.recovered_clause()
    draft = (next((row for row in query.filter(~late) if not (
        node_id and form and _changes_nothing(row, node))), None)
             or _first_not_held(query.filter(late)))

    if not draft:
        body = {"error": "No draft found"}
        if elsewhere is not None:
            body["live_elsewhere"] = elsewhere
        return jsonify(body), 404

    if node_id and draft.session_id is None:
        # The row written on the entry's current text loads, even when a
        # row written on an older one was saved after it (two devices); the
        # older one is offered beside it (below).
        draft = _current_edit_draft(node, form) or draft

    response_data = {
        "id": draft.id,
        "content": _text_of(draft),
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

    # A recording is only offered while its text is still to come, and to a
    # form that names itself also when it ended without one.
    offered = _text_to_come(draft) or (
        form is not None and draft_forms.is_sound_alone(draft))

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
            draft, node and (node.get_content() or ""), offered=offered)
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
        response_data.update(_as_recording(draft), has_stored_chunks=offered)
    if elsewhere is not None:
        response_data["live_elsewhere"] = elsewhere
    # A form offers one at a time, and asks again once the person has decided.
    beside = None if offered else _on_offer(
        _interrupted_beside(query), node, parent)
    if beside is not None:
        response_data["interrupted"] = beside

    if form is None:
        draft_forms.hand_over(
            _input_drafts(node_id, parent_id).filter(
                _no_session_in_progress_clause()), draft, older)
    return jsonify(response_data), 200


def _first_not_held(query):
    """The first recording of *query* that a form may take, as things are
    now (recording_pieces.allowed_now), or None."""
    return next((draft for draft in query
                 if not recording_pieces.allowed_now(draft).held), None)


def _is_being_finished(draft):
    """A dictation whose Stop is still being worked on (the page was left
    or reloaded meanwhile, or another device pressed it): its text is about
    to be in the draft. A Voice turn becomes an entry by itself."""
    return draft.streaming_status == "finalizing" and draft.label is None


def _text_of(draft):
    """What GET answers as the draft's text. While a dictation is being
    finished the draft's own copy can lack what became text last."""
    chunks = _is_being_finished(draft) and NodeTranscriptChunk.query.filter_by(
        session_id=draft.session_id,
    ).order_by(NodeTranscriptChunk.chunk_index).all()
    return text_left_behind(draft, chunks) if chunks else draft.get_content()


def _text_to_come(draft):
    """Whether *draft* is a recording whose text isn't whole yet: a form
    offers it, and asks for the text when the person takes it. Loaded as it
    is, half of a text would look like all of it, and what is saved of it
    would go over the rest. A recording that nobody ended counts also when
    all of it is text already, or another form has just asked: its /status
    ends it, and a Send would leave it behind, to be offered again."""
    if draft.session_id is None or draft.streaming_status == "recording":
        return draft.session_id is not None
    waiting = {"stored"}
    if _is_being_finished(draft):
        if announced_and_missing(draft):
            return True
        waiting |= {"pending", "processing"}
    return not waiting.isdisjoint(status for (status,) in db.session.query(
        NodeTranscriptChunk.status).filter_by(
        session_id=draft.session_id).distinct())


def _interrupted_beside(query):
    """The newest recording among *query* that nobody ended, or that ended
    without a text, beside the text the form gets (#1027): typed after it."""
    return _first_not_held(query.filter(db.or_(
        db.and_(Draft.streaming_status == "recording", _has_chunks_clause()),
        draft_forms.sound_alone_clause())))


def _on_offer(draft, node, parent):
    """A recording as GET names it beside the draft (``interrupted``,
    ``live_elsewhere``), or None. *node*, *parent*: as for
    settings_for_form."""
    if draft is None:
        return None
    recorded_seconds, chunk_count = recorded(draft.session_id)
    return {
        "id": draft.id,
        "label": draft.label,
        "chunk_count": chunk_count,
        "recorded_seconds": round(recorded_seconds),
        "streaming_mime_type": draft.streaming_mime_type,
        "updated_at": draft.updated_at.isoformat() + "Z",
        **settings_for_form(draft, current_user, node=node, parent=parent),
        **_as_recording(draft),
    }


def _open_elsewhere(query):
    """The newest recording among *query* that another tab or device holds
    without sending audio (streaming_session.quiet_clause: paused, or its
    connection is gone): the form offers "Continue here" (a claim with
    take_over) or to leave it there. None when there is none, and for the
    asking device's own."""
    query = query.filter(quiet_clause(), _has_chunks_clause())
    key = request_device_key()
    if key is not None:
        query = query.filter(db.or_(Draft.streaming_device_key.is_(None),
                                    Draft.streaming_device_key != key))
    return _first_not_held(query)


def _has_chunks_clause():
    return db.exists().where(
        NodeTranscriptChunk.session_id == Draft.session_id)


def _chunk_count(session_id):
    return NodeTranscriptChunk.query.filter_by(session_id=session_id).count()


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

    Among them the recordings made for pieces that came after their
    recording had ended (A.247, utils/recording_pieces): ``recovered`` and
    ``note``, a sentence to show beside it.

    With ``?device_key=`` (an app that knows the field below; an older one
    gets the list as before) also, after them and with ``live_elsewhere``,
    the ones another tab or device holds but sends no audio for
    (streaming_session.quiet_clause: paused, or its connection is gone): the
    person may go on with it here, and it stops there (a claim with
    take_over). The asking device's own of these are ordinary ones: its app
    was closed and opened again.

    ``recorded_seconds`` is how long the recording is: the clock of an app
    that continues it goes on from there (A.249).

    Returns the most recent interrupted draft regardless of parent context,
    so recovery works from any entry point (Reflect, Orient, Log resume).
    """
    query = Draft.query.filter(
        Draft.user_id == current_user.id,
        Draft.session_id.isnot(None),
        Draft.streaming_status == 'recording',
        Draft.llm_node_id.is_(None),
        answer_recordings.not_answer_clause(),
    ).order_by(Draft.updated_at.desc())

    drafts = query.filter(not_live_clause()).all()
    elsewhere = set()
    device_key = request_device_key()
    if device_key is not None:
        quiet = query.filter(quiet_clause()).all()
        elsewhere = {d.id for d in quiet
                     if d.streaming_device_key != device_key}
        drafts = sorted(
            drafts + [d for d in quiet if d.id not in elsewhere],
            key=lambda d: d.updated_at, reverse=True,
        ) + [d for d in quiet if d.id in elsewhere]
    notes = recording_pieces.notes_for(
        current_user.id, [d.session_id for d in drafts])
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

        recorded_seconds, chunk_count = recorded(draft.session_id)
        if chunk_count == 0:
            continue
        # All of it was said in a live conversation and is answered there
        # (utils/call_recording): nothing was interrupted.
        if not call_recording.holds_sound(draft):
            call_recording.forget_if_old(draft)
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
            "recorded_seconds": round(recorded_seconds),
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
        if draft.session_id in notes:
            entry["recovered"] = True
            entry["note"] = notes[draft.session_id]
        if draft.id in elsewhere:
            entry["live_elsewhere"] = True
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

    409 ``session_live`` while another tab or device records it, or holds it
    paused, and it has audio: nothing is deleted under a person who is
    speaking. The writer itself (its device_key) may.

    What a device still holds of the recording and sends later is kept as a
    recording of its own, which goes to no model before the person takes it
    up (utils/recording_pieces); not so what the device sends on which they
    pressed Discard, when it names itself (device_key).
    """
    from backend.utils.recording_files import remove_folder

    form = draft_forms.of_query(request.args)
    device_key = request_device_key()
    draft = _own_session(session_id)
    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404
    try:
        draft = recording_pieces.locked_draft(draft.id)
    except SessionBusy:
        return session_busy_response()
    if draft is None:
        return jsonify({"error": "Streaming session not found"}), 404
    if (session_is_live(draft)
            and not (device_key is not None
                     and draft.streaming_device_key == device_key)
            and _chunk_count(session_id) > 0):
        db.session.rollback()
        return jsonify({
            "error": ("This recording is still in progress in another tab "
                      "or on another device."),
            "code": "session_live",
        }), 409
    draft_id = draft.id
    audio_dir = _session_dir(draft.user_id, draft.session_id)

    NodeTranscriptChunk.query.filter_by(session_id=session_id).delete()
    recording_pieces.say_how_it_ended(
        draft, recording_pieces.DISCARDED,
        device_key if valid_device_key(device_key) else None)
    draft_forms.end_recording(session_id, current_user.id, form)
    db.session.commit()

    # The files once nothing names them any more: a piece that comes in this
    # moment finds the recording gone and gets a folder of its own.
    remove_folder(audio_dir, current_app.logger)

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
    parent_id = remembered_place(data.get("parent_id"), current_user.id)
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
        streaming_audio_at=datetime.utcnow(),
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
    recording_pieces.new_memory(current_user.id, session_id)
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
    the session before is told so on its next chunk, finalize or
    transcription stream, and stops. What it still holds is taken all the
    same (#769). The claim stamps the session alive (#320), so it is no
    longer offered for recovery elsewhere.

    409 session_live while another device or tab is recording the session.
    One that holds it but has sent no audio for LIVE_SESSION_WINDOW_SEC
    (paused, or without a connection; the lists name it with
    live_elsewhere) gives way, and any does with ``take_over``: the person
    said that it stops there (#752).
    400 session_not_active once it is no longer recording, 404
    session_not_found. The same device may claim again (a retried claim).
    A session without audio past EMPTY_SESSION_EXPIRES_AFTER (or
    released), and one with audio inactive for a day, are continued only
    past the checks of a start (utils/recording_limits.audio_refusal).

    Request body: { "device_key": "...", "take_over": true (optional) }

    Returns: { "session_id", "draft_id", "next_chunk_index" }:
    next_chunk_index is the first number of the stretch that begins here
    (utils/recording_pieces.begin_stretch). The continuing recorder numbers
    from there, so it never uses a number the device before it used, and a
    chunk that one sends late has its place before these.
    """
    data = request.get_json(silent=True) or {}
    device_key = data.get("device_key")
    if not valid_device_key(device_key):
        return jsonify({"error": "Missing or invalid device_key"}), 400
    take_over = data.get("take_over") is True

    not_found = (jsonify({
        "error": "Streaming session not found",
        "code": "session_not_found",
    }), 404)
    draft = _own_session(session_id)
    if not draft:
        return not_found
    draft_id = draft.id

    # A recording without audio whose time ran out, or one inactive for a
    # day, is continued only past the checks of a start
    # (utils/recording_limits.audio_refusal). Before the row lock below:
    # the account's lock is always taken first, as a chunk upload does.
    from backend.utils.recording_limits import audio_refusal
    refused = audio_refusal(draft)
    if refused is not None:
        return refused

    # Locked: a chunk upload being stored now finishes first, and no form
    # ends the recording meanwhile. The row is read again under the lock.
    try:
        draft = recording_pieces.locked_draft(draft_id)
    except SessionBusy:
        return session_busy_response()
    if draft is None:
        return not_found
    if not (draft.streaming_status == "recording"
            and recording_pieces.is_open(draft)):
        db.session.rollback()
        return jsonify({
            "error": "This recording has already ended.",
            "code": "session_not_active",
        }), 400
    if (session_is_live(draft) and draft.streaming_device_key != device_key
            and not (take_over or session_is_quiet(draft))):
        db.session.rollback()
        return jsonify({
            "error": ("This recording is still in progress in another tab "
                      "or on another device."),
            "code": "session_live",
        }), 409

    # A recording made for late pieces of another one stops following that
    # one here: what holds for it now is written into it.
    recording_pieces.settle(draft)
    next_chunk_index = recording_pieces.begin_stretch(draft)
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


@drafts_bp.route("/streaming/<session_id>/alive", methods=["POST"])
@login_required
def keep_streaming_alive(session_id):
    """
    The recording app still holds this recording although no audio comes: it
    is paused, or its audio is on its way (#752). So it stays that device's
    for ``valid_for`` seconds, and no form takes it meanwhile
    (utils/streaming_session). Once nothing has been said for
    ALIVE_WITHOUT_AUDIO it no longer does; other devices may take it over by
    hand earlier, once no audio came for LIVE_SESSION_WINDOW_SEC.

    Request body: { "device_key": "...", "resumed": true, "asleep": true
    (both optional) }: *resumed* when the person pressed Resume, so audio is
    about to come; *asleep* when the phone is about to suspend the app, which
    then can't ask again: valid for as long as a pause may last.

    Returns { "recording": "open" | "continued_elsewhere" | "ended" (as a
    chunk's answer), "valid_for": seconds (180; longer for *asleep*; 0 when
    the recording isn't held for the device), "again_in": seconds until the
    app says so again, or null: not before the next audio or Resume,
    "message": as a chunk's answer }. 404 for a recording the server does
    not know.
    """
    data = request.get_json(silent=True) or {}
    device_key = request_device_key()
    draft = _own_session(session_id)
    memory = recording_pieces.memory_of(current_user.id, session_id)
    if draft is None and memory is None:
        return jsonify({
            "error": "Streaming session not found",
            "code": "session_unknown",
        }), 404
    valid_for = 0
    if (draft is not None and draft.streaming_status == "recording"
            and not is_taken_over(draft, device_key)):
        resumed = data.get("resumed") is True
        valid_for = keep_alive(draft, resumed=resumed,
                               asleep=data.get("asleep") is True)
        if resumed and memory is not None:
            memory.text_asked_at = None     # as a claim (begin_stretch)
        db.session.commit()
    state, message = recording_pieces.tell(draft, memory, device_key)
    body = {
        "recording": state,
        "valid_for": valid_for,
        "again_in": ALIVE_AGAIN_IN_SEC if valid_for else None,
    }
    if message:
        body["message"] = message
    return jsonify(body), 200


def _discard_staged(staged):
    """Remove the encrypted files an upload staged and will not use."""
    for encrypted, _final in staged:
        pathlib.Path(encrypted).unlink(missing_ok=True)


def _move_staged(staged):
    """Move an upload's staged files into place, in order (the init segment
    before the chunk)."""
    for encrypted, final in staged:
        os.replace(encrypted, final)


def _queue_stored_chunks(session_id, chunks):
    """Queue *chunks* (rows read as 'stored') for transcription, each
    chunk claimed before it is queued
    (utils/audio_storage.claim_and_queue_chunks). Returns the task ids
    (none when another request took them all)."""
    from backend.tasks.streaming_transcription import transcribe_chunk_batch
    from backend.utils.audio_storage import claim_and_queue_chunks
    return claim_and_queue_chunks(session_id, chunks, transcribe_chunk_batch)


# Answers for a chunk past the limits on one recording
# (utils/recording_limits); audio accepted before stays.
_CHUNK_TOO_LARGE = (
    {"error": "This part of the recording is larger than Loore accepts.",
     "code": "chunk_too_large"}, 413)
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


# ── A piece of audio ────────────────────────────────────────────────────

# INTRODUCED HEURISTIC: how often an upload looks for its piece's place.
# Between a look and the draft's row lock another request can take the place
# or close the recording (a claim, a Stop, a form, another copy of the
# piece); each of them can do so once, so the second look normally holds.
# After the last one the app gets 503 and sends the piece again.
_PLACE_ATTEMPTS = 3


class _Piece(NamedTuple):
    """One uploaded piece of audio, as its request describes it."""
    session_id: str     # the recording it was recorded for
    number: int
    digest: str
    sent_digest: bool   # the app compares digests (it knows A.247)
    ext: str            # ".webm" or ".mp4"
    mime: str
    device_key: str     # None from a client older than #388
    recorded_by_me: bool    # the app names this account as the recorder
    store_only: bool        # a live conversation writes the words down
    file: object

    @property
    def writer_key(self):
        """The key as a recording may store it, or None."""
        return self.device_key if valid_device_key(self.device_key) else None


def _read_piece(session_id):
    """(the piece the request carries, None), or (None, the answer to a
    request that can't be one)."""
    from backend.utils import recording_limits
    # Larger than a chunk can be: refused before the body is read.
    if recording_limits.body_too_large(
            recording_limits.MAX_STREAMING_CHUNK_BYTES):
        return None, _limit_response(_CHUNK_TOO_LARGE)
    if "chunk" not in request.files:
        return None, (jsonify({"error": "Missing chunk file"}), 400)
    number = request.form.get("chunk_index")
    if number is None:
        return None, (jsonify({"error": "Missing chunk_index"}), 400)
    try:
        number = int(number)
    except ValueError:
        number = -1
    if not 0 <= number < recording_pieces.MAX_NUMBER:
        return None, (jsonify({"error": "Invalid chunk_index"}), 400)
    # Normalize the chunk's mime to a family prefix; older frontends
    # without the field send WebM by definition.
    mime = _mime_family(request.form.get("mime_type", "audio/webm"))
    if mime not in ("audio/webm", "audio/mp4"):
        return None, (jsonify({
            "error": f"Unsupported audio mime: {mime}",
        }), 400)
    upload = request.files["chunk"]
    digest = recording_pieces.digest_of(upload.stream)
    sent = (request.form.get("sha256") or "").strip().lower()
    if sent and sent != digest:
        return None, (jsonify({
            "error": ("This part of the recording did not arrive whole. "
                      "It will be sent again."),
            "code": "digest_mismatch",
        }), 400)
    return _Piece(
        session_id=session_id, number=number, digest=digest,
        sent_digest=bool(sent),
        ext=".mp4" if mime == "audio/mp4" else ".webm", mime=mime,
        device_key=request_device_key(),
        recorded_by_me=(request.form.get("recorded_by")
                        == str(current_user.id)),
        store_only=request.form.get("store_only") == "1",
        file=upload), None


def _own_session(session_id):
    """The current user's draft that is this recording, or None."""
    return Draft.query.filter_by(
        session_id=session_id, user_id=current_user.id).first()


def _piece_answer(piece, stored_in, status, code, **more):
    """The answer for a piece the server holds, in the recording
    *stored_in*. The app deletes its copy of the audio on this answer, and
    learns what became of the recording it sends to."""
    draft = _own_session(piece.session_id)
    memory = recording_pieces.memory_of(current_user.id, piece.session_id)
    state, message = recording_pieces.tell(
        draft, memory, piece.device_key,
        moved=recording_pieces.moved_because(
            current_user.id, piece.session_id, stored_in))
    body = {
        "chunk_index": piece.number,
        "status": status,
        "sha256": piece.digest,
        "session_id": stored_in,
        "recording": state,
        **more,
    }
    if message:
        body["message"] = message
    return jsonify(body), code


def _chunk_row(session_id, number):
    return NodeTranscriptChunk.query.filter_by(
        session_id=session_id, chunk_index=number).first()


def _line_of(piece):
    """What is written down of the very same audio (StreamingPiece), or
    None."""
    return recording_pieces.known_piece(
        current_user.id, piece.session_id, piece.number, piece.digest)


def _held_already(piece, known):
    """The 200 for the very same audio, accepted before (*known*, _line_of:
    another copy of the upload, or one whose answer was lost), whatever
    became of the recording since; else None."""
    if known is None:
        return None
    row = _chunk_row(known.stored_in, piece.number)
    if (row is not None and row.status == "failed"
            and recording_pieces.is_open(_own_session(known.stored_in))):
        return None     # taken once more (recording_pieces.why_no_place)
    return _piece_answer(piece, known.stored_in,
                         row.status if row is not None else "received", 200)


def _held_from_before(piece, draft):
    """For a piece stored before digests were written down: the 200 when it
    is the same audio, else None. Compared with the stored file. Once that
    is joined with its neighbours there is nothing to compare: the writer's
    piece is then taken for the same one, as it was before, and another
    device's gets a place of its own (#769)."""
    row = _chunk_row(draft.session_id, piece.number)
    if (row is None or row.status == "failed"
            # Answered in a live conversation before it arrived: nothing of
            # it is there, and its stream's header may be needed (_store).
            or row.error == call_recording.LET_GO
            or recording_pieces.digests_written_down(draft.session_id,
                                                     piece.number)):
        return None
    from backend.utils.encryption import decrypt_file
    from backend.utils.recording_files import audio_files
    stored = [audio.path for audio in audio_files(
        _session_dir(current_user.id, draft.session_id))
        if audio.first == audio.last == piece.number]
    if not stored:
        if is_taken_over(draft, piece.device_key):
            return None
        return jsonify({"chunk_index": piece.number,
                        "status": row.status}), 200
    digest = recording_pieces.digest_of(
        io.BytesIO(decrypt_file(str(stored[0]))))
    if digest != piece.digest:
        return None
    return _piece_answer(piece, draft.session_id, row.status, 200)


def _recording_of(piece):
    """(draft, memory, answer): the recording a piece was sent for, its
    draft while it is there and what is remembered of it. *answer* instead
    for one the server knows nothing about: the app keeps the audio."""
    draft = _own_session(piece.session_id)
    memory = recording_pieces.memory_of(current_user.id, piece.session_id)
    if recording_pieces.answered_live(memory):
        # What it holds is in the thread, and answered there.
        return None, None, _piece_answer(piece, piece.session_id,
                                         "received", 200)
    if draft is None and memory is None:
        # An app that says who recorded it gets a place for the audio, also
        # when the server has forgotten the recording. Not another
        # account's: nothing of a recording is added to somebody else's.
        if (not piece.recorded_by_me or recording_pieces.is_another_accounts(
                current_user.id, piece.session_id)):
            return None, None, (jsonify({
                "error": "Streaming session not found",
                "code": "session_unknown",
            }), 404)
        memory = recording_pieces.forgotten_memory(current_user,
                                                   piece.session_id)
        db.session.commit()
    elif memory is None:
        memory = recording_pieces.ensure_memory(draft)
        db.session.commit()
    if draft is None and recording_pieces.discarded_here(
            memory, piece.device_key):
        return None, None, (jsonify({
            "error": "This recording was discarded here.",
            "code": "session_discarded",
        }), 404)
    return draft, memory, None


def _place_for(piece):
    """(the draft the piece goes into, answer): *answer* instead when the
    server has the audio already, or can't take it now."""
    answer = _held_already(piece, _line_of(piece))
    if answer is not None:
        return None, answer
    draft, memory, answer = _recording_of(piece)
    if answer is None and draft is not None:
        answer = _held_from_before(piece, draft)
    if answer is not None:
        return None, answer
    why = recording_pieces.why_no_place(draft, memory, piece)
    if why is None:
        return draft, None
    if why == recording_pieces.FULL and not piece.sent_digest:
        # An installed app stops at this answer, says it and saves what was
        # taken; it would go on for ever if its audio were taken.
        from backend.utils.recording_limits import length_refusal
        words, code = length_refusal(draft)
        return None, (jsonify({"error": words, "code": code}), 400)
    return recording_pieces.own_recording(
        current_user, piece, draft, memory, why)


def _stage_header(piece, upload_path, chunk_dir):
    """(files to move into place, the stream's header as the ledger keeps
    it, an answer): the header of the stream that *piece* opens, when it
    opens one."""
    # A recording's first piece carries the format's init segment — the
    # bytes that every later batch needs as a prefix to remain a valid file
    # (WebM: EBML/Segment/Tracks; fMP4: ftyp+moov). Extract and stage it
    # now, before the upload file is encrypted.
    #
    # Reject the upload if extraction fails: batch 1 (chunks 0..19) would
    # still succeed because chunk 0 carries its own header, but any batch
    # starting at chunk 20+ would fail silently for want of an init segment.
    # Better to surface the problem on the first chunk than silently lose
    # later audio.
    if piece.number == 0:
        # Narrow to the failure modes that actually signal "bad browser
        # output": ValueError from the EBML/ISOBMFF walker and OSError
        # from the file write. Anything else (e.g. KMS outage in
        # encrypt_file) is not the client's fault and should propagate as
        # a 500 by the usual Flask error path rather than getting
        # misattributed to a parse failure the user can't do anything
        # about.
        try:
            staged = persist_init_segment(upload_path, chunk_dir, stage=True)
        except (ValueError, OSError) as exc:
            # A ValueError's message is the stream walker's own
            # (webm_utils: element names, offsets), never the audio, so it
            # stays in the log and the response; an OSError's text names
            # server paths, so it is replaced.
            detail = (str(exc) if isinstance(exc, ValueError)
                      else "the server could not store the recording")
            current_app.logger.exception(
                "Failed to extract init segment from chunk 0 of "
                "session %s: %s (%s)", piece.session_id,
                describe_exception(exc), detail)
            # 400 Bad Request: the client sent bytes the server can't
            # parse. Not a server failure, so it shouldn't count in the
            # 5xx alert dashboards.
            return [], None, (jsonify({
                "error": "Could not parse init segment from first chunk",
                "detail": detail,
                "code": "init_parse_failed",
            }), 400)
        return ([staged] if staged else []), _header_bytes(staged), None
    if not chunk_is_init_bearing(upload_path):
        return [], None, None
    # A chunk N>0 that carries its own stream header came from a fresh
    # recorder: a device that continues the recording (#124). Persist its
    # init under an index-suffixed name so transcription can split the
    # batch into subsessions instead of binary-concatenating incompatible
    # streams (which silently drops the pre-resume audio at remux).
    #
    # Unlike chunk 0 we do NOT reject the upload on extraction failure: the
    # chunk's audio is real and already streamed once — rejecting would
    # lose it outright, while keeping it preserves at worst today's
    # behavior for this subsession.
    try:
        staged = persist_init_segment(
            upload_path, chunk_dir, index=piece.number, stage=True)
    except (ValueError, OSError) as exc:
        current_app.logger.exception(
            "Failed to extract subsession init from chunk %s of "
            "session %s: %s", piece.number, piece.session_id,
            describe_exception(exc))
        return [], None, None
    return ([staged] if staged else []), _header_bytes(staged), None


def _header_bytes(staged):
    """(bytes, file ending) of a staged header as the ledger keeps it
    (recording_pieces.header_for), or None."""
    if not staged:
        return None
    path, final = (pathlib.Path(name) for name in staged)
    if path.stat().st_size > recording_pieces.MAX_HEADER_BYTES:
        return None
    enc = ".enc" if final.name.endswith(".enc") else ""
    ext = pathlib.Path(final.name.removesuffix(".enc")).suffix
    return path.read_bytes(), ext + enc


def _stage_streams_header(piece, chunk_dir):
    """For a piece that goes into a recording of its own: the header of the
    stream it was cut from, unless that recording has it already. Taken
    from the ledger; for a recording that started before there was one, from
    its folder."""
    from backend.utils.recording_files import header_start, headers
    there = headers(chunk_dir, piece.ext)
    known = recording_pieces.header_for(current_user.id, piece.session_id,
                                        piece.number)
    if known is None:
        found = headers(_session_dir(current_user.id, piece.session_id),
                        piece.ext)
        start = header_start(found, piece.number)
        if start is None:
            return []
        path = found[start]
        known = (start, path.read_bytes(),
                 piece.ext + (".enc" if path.name.endswith(".enc") else ""))
    start, content, ext = known
    if start in there or not ext.startswith(piece.ext):
        return []
    path = chunk_dir / f"upload-{uuid.uuid4().hex}{ext}"
    path.write_bytes(content)
    name = init_segment_name(ext, None if start == 0 else start)
    return [(str(path), str(chunk_dir / name))]


def _take_in(piece):
    """Store the piece in the place that is its own now. The answer, or
    None when that place went while its files were being prepared: look
    again."""
    from backend.utils.recording_limits import audio_refusal
    try:
        draft, answer = _place_for(piece)
    except IntegrityError:
        # Another request has just written down the same recording.
        db.session.rollback()
        return None
    if answer is not None:
        return answer
    # A recording that holds audio takes more whatever the gap (#341); the
    # first audio of one without audio whose time ran out is a new start
    # (utils/recording_limits.audio_refusal).
    refused = audio_refusal(draft)
    if refused is not None:
        return refused
    draft_id, stored_in = draft.id, draft.session_id
    db.session.commit()

    chunk_dir = _session_dir(current_user.id, stored_in)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunk_path = chunk_dir / piece_name(piece.number, piece.ext)
    # Two copies can arrive at once: each writes a file of its own, which
    # is encrypted and then moved into place, so neither reads or deletes
    # the other's half-written file. (Not "chunk_*": playback lists those.)
    upload_path = chunk_dir / f"upload-{uuid.uuid4().hex}{piece.ext}"
    # The files this upload puts in place, as (encrypted file under a name
    # of its own, final path): the stream's header when it is needed, then
    # the chunk. Encrypting needs a KMS call, so it happens here, before
    # the draft row is locked; the files are moved into place only under
    # the lock, once the chunk may still be stored (#388).
    staged = []
    answer = None
    try:
        piece.file.stream.seek(0)
        piece.file.save(upload_path)
        # Measured once stored: a request may carry no Content-Length.
        refused = _stored_chunk_size_error(upload_path, chunk_dir,
                                           piece.number)
        if refused is not None:
            return refused
        files, header, refused = _stage_header(piece, upload_path, chunk_dir)
        staged += files
        if refused is not None:
            return refused
        if stored_in != piece.session_id and header is None:
            staged += _stage_streams_header(piece, chunk_dir)
        staged.append(stage_encrypted_file(upload_path, chunk_path))
        # The first audio of a recording (or audio that counts as a new
        # start) is asked again here: the check above ended with its
        # commit, before the file was encrypted, and what it counts (the
        # open recordings, the audio waiting for its transcript) is the
        # chunk rows. Asked now, the account's lock stays held through this
        # chunk's row and its commit below, so first chunks of several
        # recordings that arrive together are counted one after the other.
        # The account's lock comes before the draft row's, as in a claim.
        # For a recording that holds audio this asks nothing and takes no
        # lock.
        draft = _own_session(stored_in)
        if draft is not None:
            refused = audio_refusal(draft)
            if refused is not None:
                return refused
            answer = _store(piece, draft_id, stored_in, staged, header)
    except FileNotFoundError:
        # The folder went under it: the recording was discarded or sent in
        # this moment. Look again.
        db.session.rollback()
        if _own_session(stored_in) is not None:
            raise
    finally:
        # What was not moved into place, whichever way this ended.
        upload_path.unlink(missing_ok=True)
        _discard_staged(staged)
    if answer is None and _own_session(stored_in) is None:
        # Its draft went meanwhile, and its folder with it.
        try:
            chunk_dir.rmdir()
        except OSError:
            pass
    return answer


def _store(piece, draft_id, stored_in, staged, header):
    """Under the draft row's lock: ask again whether the piece still has
    this place, move its files there and write the row and the ledger's
    line in one commit. Only quick steps: no KMS call or other network wait
    (recording_device.lock_writer_key). None: look again."""
    try:
        draft = recording_pieces.locked_draft(draft_id)
    except SessionBusy:
        return session_busy_response()
    known = _line_of(piece)
    answer = _held_already(piece, known)
    if answer is not None:
        # Another copy of the same upload was quicker (#88, #371).
        db.session.rollback()
        return answer
    memory = recording_pieces.memory_of(current_user.id, stored_in)
    if memory is None or not recording_pieces.takes(draft, memory, piece):
        db.session.rollback()
        return None
    chunk_dir = _session_dir(current_user.id, stored_in)
    row = _chunk_row(stored_in, piece.number)
    # A chunk that arrives after a live conversation has let go of it
    # (utils/call_recording): only its stream's header is still needed.
    is_answered = row is not None and row.error == call_recording.LET_GO
    if is_answered:
        _discard_staged([staged.pop()])
    # The recording's bytes, counted again under the lock with the chunks
    # moved into place since the check before encrypting.
    too_large = _staged_size_error(staged, chunk_dir, piece.number)
    if too_large is not None:
        db.session.rollback()
        return too_large

    if recording_pieces.is_spoken_on(memory):
        memory.text_asked_at = None     # as a claim (begin_stretch)
    if recording_pieces.highest_number(stored_in) is None:
        # The recording's first audio says what format it is in.
        draft.streaming_mime_type = piece.mime
    if row is None:
        # Chunks are stored on disk first; transcription is batched every
        # 20 chunks (20 × 15s = 5min) for better Whisper quality.
        row = NodeTranscriptChunk(
            session_id=stored_in,
            node_id=None,  # No node yet - this is draft-based
            chunk_index=piece.number, status="stored")
        db.session.add(row)
    elif not is_answered:
        # A chunk whose text could not be made (why_no_place).
        row.status = "stored"
        row.error = None
    recording_pieces.remember_piece(
        current_user.id, piece.session_id, piece.number, piece.digest,
        stored_in, header=header, known=known)
    try:
        db.session.flush()
    except IntegrityError:
        # The same audio was stored in another recording in this moment
        # (its copy found this one closed): that one stays.
        db.session.rollback()
        return None
    if header is not None and known is None:
        recording_pieces.header_has_come(stored_in, piece.number)
    if not is_taken_over(draft, piece.device_key):
        # A chunk is its writer's sign of life (#320) — unless the tab
        # already released the session: an upload still in flight when the
        # tab left must not make it live again. A late piece from the
        # device before says nothing about the one that records now.
        stamp_session_alive(stored_in, only_if_unreleased=True, audio=True)
    # In place before the commit, so no row is there without its file.
    _move_staged(staged)
    db.session.commit()
    if is_answered:
        return _piece_answer(piece, stored_in, "completed", 200)
    return _stored_answer(piece, draft_id, stored_in)


def _stored_answer(piece, draft_id, stored_in):
    """Queue a batch when there are chunks enough for one, and answer."""
    from backend.utils.recording_ai_usage import kept_from_ai
    # Check if we have enough stored chunks for a batch (20 × 15s = 5min)
    from backend.utils.recording_limits import BATCH_CHUNKS
    stored_chunks = NodeTranscriptChunk.query.filter_by(
        session_id=stored_in, status='stored',
    ).order_by(NodeTranscriptChunk.chunk_index).all()
    draft = db.session.get(Draft, draft_id)
    memory = recording_pieces.memory_of(current_user.id, stored_in)
    enough = 1 if recording_pieces.text_is_awaited(memory) else BATCH_CHUNKS
    more = {}
    if draft is None or piece.store_only or len(stored_chunks) < enough:
        pass
    elif kept_from_ai(draft, stored_chunks):
        # Not for AI now, or the recording waits for the person.
        db.session.commit()
    else:
        # The first BATCH_CHUNKS stored chunks; a chunk another upload of
        # this recording queued meanwhile is left to that one
        # (_queue_stored_chunks).
        task_ids = _queue_stored_chunks(stored_in,
                                        stored_chunks[:BATCH_CHUNKS])
        if task_ids:
            more = {"task_id": task_ids[0], "batch_queued": True}
    current_app.logger.info(
        "Received audio chunk %s for session %s, stored in %s%s",
        piece.number, piece.session_id, stored_in,
        f", queued {more['task_id']}" if more else "")
    return _piece_answer(piece, stored_in, "stored", 202, **more)


@drafts_bp.route("/streaming/<session_id>/audio-chunk", methods=["POST"])
@body_limit(MAX_STREAMING_CHUNK_BYTES + FORM_OVERHEAD_BYTES)
@login_required
def upload_streaming_chunk(session_id):
    """
    Upload an audio chunk for streaming transcription.

    Receives an audio chunk, stores it, and queues it for transcription.
    When transcription completes, the text is appended to the draft content.

    No audio is refused for having no place (A.247,
    utils/recording_pieces): a chunk is stored in the stretch it was
    recorded in, also after another device went on with the recording, and
    one whose recording has ended, is full, or holds other audio under its
    number gets a recording of its own, which is offered to the person like
    an interrupted one. The same audio again (by its digest) is answered
    with what is there. Written for an app that deletes its copy of the
    audio only after an answer that names its digest.

    Expects multipart/form-data with:
    - chunk: audio file blob
    - chunk_index: integer: the chunk's place, counted from 0 by the device
      that started the recording and from next_chunk_index by one that
      claimed it
    - mime_type: optional, family-only or codec-qualified MIME of the
      chunk (e.g. 'audio/webm', 'audio/mp4;codecs=mp4a.40.2'). Defaults
      to 'audio/webm' for backward compatibility with pre-MP4 frontends.
    - device_key: optional, the recording device's key (#388)
    - sha256: optional, the digest (hex) of the chunk's bytes. 400
      ``digest_mismatch`` when they arrived otherwise.
    - recorded_by: optional, the id of the account it was recorded under.
      With it a recording the server knows nothing about any more still
      gets a place; without it, or for another account's, 404
      ``session_unknown`` and the app keeps the audio. 404
      ``session_discarded``: the person discarded it on this device.
    - store_only: optional, "1" while a live conversation goes on
      (utils/call_recording): its words are written down live, so the
      chunk is kept and nothing is transcribed. Whatever is still stored
      is transcribed with the first chunk sent without it, or by the
      finalize.

    Limits on one recording (utils/recording_limits; a recording of four
    hours reaches MAX_RECORDED_SECONDS, and the apps then stop and finalize
    with the chunks taken): a chunk over MAX_STREAMING_CHUNK_BYTES gets 413
    ``chunk_too_large``, one past MAX_RECORDED_SECONDS a recording of its
    own (from an app that sends no sha256 400 ``chunk_index_out_of_range``
    with LONGEST_RECORDING_TEXT), and a chunk
    that would take the recording past MAX_STREAMING_SESSION_BYTES 413
    ``recording_too_large``. Nothing of it is stored; the chunks accepted
    before stay. A re-sent chunk is not counted twice. A recording that
    holds audio is never refused a chunk for quiet time or the usage limit.
    The first chunk of a recording without audio past
    EMPTY_SESSION_EXPIRES_AFTER (or released) is a new start, as is a
    recording of its own: 402 at the usage limit, 429 past the count; a
    recording with audio inactive for a day must fit under the count again
    (utils/recording_limits.audio_refusal). A recording's first audio is
    asked once more right before its row is stored, under the account's
    lock.

    Returns 202 (200 when the server had it already):
    { "chunk_index": 0, "status": "stored", "sha256": "...",
      "session_id": the recording that holds the chunk,
      "recording": "open" | "full" | "continued_elsewhere" | "ended", the
      one in the URL, as it is for this device,
      "message": a sentence for the person, when there is something to say,
      "task_id", "batch_queued": when a batch was queued }
    """
    piece, answer = _read_piece(session_id)
    if answer is not None:
        return answer
    for _attempt in range(_PLACE_ATTEMPTS):
        try:
            answer = _take_in(piece)
        except ObjectDeletedError:
            # Its recording was discarded or sent in this very moment.
            db.session.rollback()
            continue
        if answer is not None:
            return answer
    return session_busy_response()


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
    (#388): this device's total is not the session's. 409 session_ended
    (with node_id once it is an entry) when it was ended elsewhere, by a
    form, another Stop or a discard. Every chunk the server took is kept,
    unless it was discarded, and there is nothing to finalize. 200 for the
    same device's Stop sent again (its first answer was lost).

    Request body:
    {
        "total_chunks": 5  // One past this device's last chunk: its
                           // stretch's first number (0, or the claim's
                           // next_chunk_index) plus its chunks
        "device_key": "..."  // optional, the recording device (#388)
        "label": "Voice",  // optional
        "parent_id": 123,  // optional, the thread a Voice turn continues
        "gave_way": true,  // optional: it ran along with a live
                        // conversation that was over before Stop, and the
                        // page has said that Loore answers after Stop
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

    draft = _own_session(session_id)
    ended = _finalize_after_the_end(session_id, draft, device_key)
    if ended is not None:
        return ended

    total_chunks = data.get("total_chunks")
    label = data.get("label")  # 'Voice', or none (_RECORDING_LABELS)
    err = _recording_label_error(label, draft)
    if err is not None:
        return err
    # thread parent for LLM chain
    parent_id = remembered_place(data.get("parent_id"), current_user.id)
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
    # for chunks that never come (utils/recording_limits): the stretch must
    # have begun, and its own part be one a recording can have.
    from backend.utils.recording_limits import (
        CHUNKS_AFTER_FULL, MOST_STREAMING_CHUNKS, int_in_range,
    )
    if int_in_range(total_chunks, 0, recording_pieces.MAX_NUMBER) is None:
        return jsonify({"error": "Invalid total_chunks"}), 400

    draft_id = draft.id
    # Locked from here to the commit, and everything asked again: a claim, a
    # form or another finalize (a retry, or two devices) may have come in
    # since (#388). Of two finalizes one moves the session on and queues the
    # task.
    try:
        draft = recording_pieces.locked_draft(draft_id)
    except SessionBusy:
        return session_busy_response()
    ended = _finalize_after_the_end(session_id, draft, device_key)
    if ended is not None:
        db.session.rollback()
        return ended
    stretch, own_chunks = divmod(total_chunks, recording_pieces.STRETCH_STEP)
    if (own_chunks > MOST_STREAMING_CHUNKS + CHUNKS_AFTER_FULL
            or stretch >= recording_pieces.ensure_memory(draft).stretches):
        db.session.rollback()
        return jsonify({"error": "Invalid total_chunks"}), 400
    draft.streaming_status = "finalizing"
    # The live conversation it ran along with was over before Stop.
    gave_way = data.get("gave_way") is True
    recording_finish.asked(draft, label=label, parent_id=parent_id,
                           model=model, client=request_client(), entry=entry,
                           gave_way=gave_way)
    draft.streaming_end_index = total_chunks
    # The whole recording's chunks: what the devices before this one left,
    # and this one's own.
    draft.streaming_total_chunks = own_chunks + _chunks_before(
        session_id, stretch)
    all_chunks = draft.streaming_total_chunks
    db.session.commit()

    # Queue finalization task
    from backend.tasks.streaming_transcription import finalize_draft_streaming

    try:
        task_id = finalize_draft_streaming.delay(
            session_id=session_id,
            total_chunks=all_chunks,
            label=label,
            user_id=current_user.id,
            parent_id=parent_id,
            model=model,
            # The reply placeholder is made in the task, outside this
            # request: hand it the app the user is talking from.
            client=request_client(),
            entry=entry,
            **({"gave_way": True} if gave_way else {}),
        ).id
    except Exception as e:  # noqa: BLE001 - finish_lost_recordings sends it
        current_app.logger.error(
            f"Streaming session {session_id}: the finalize task was not "
            f"queued: {type(e).__name__}")
        task_id = None

    # Log chunk status at time of finalize request
    existing_chunks = NodeTranscriptChunk.query.filter_by(session_id=session_id).all()
    chunk_summary = [(c.chunk_index, c.status) for c in existing_chunks]
    current_app.logger.info(
        f"Finalizing streaming session {session_id}, "
        f"total_chunks: {total_chunks}, task: {task_id}, "
        f"existing_chunks_in_db: {chunk_summary}"
    )

    return jsonify({
        "message": "Finalization started",
        "task_id": task_id,
        "draft_id": draft_id,
        "total_chunks": total_chunks
    }), 202


def _chunks_before(session_id, stretch):
    """How many chunks the stretches before *stretch* left."""
    if not stretch:
        return 0
    return NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == session_id,
        NodeTranscriptChunk.chunk_index
        < stretch * recording_pieces.STRETCH_STEP).count()


def _finalize_after_the_end(session_id, draft, device_key):
    """The answer to a Stop when the recording isn't this device's to stop
    any more, or was stopped already; None while it is. *draft*: the
    recording's, or None when it is gone."""
    memory = recording_pieces.memory_of(current_user.id, session_id)
    answered = recording_pieces.answered_live(memory)
    if draft is None and (memory is None or device_key is None or answered):
        return jsonify({"error": "Streaming session not found"}), 404
    if answered:
        # By the Stop of the live conversation it ran along with, whose
        # answer never came to this page: the status brings it.
        return jsonify({
            "error": "Streaming session is not in recording state"}), 400
    how = memory.ended_how if draft is None else None
    if draft is None:
        # Of a discarded one: the device it was discarded on, no writer.
        writer = (None if how == recording_pieces.DISCARDED
                  else memory.device_key)
    else:
        writer = draft.streaming_device_key
        if draft.streaming_status == "recording" \
                and not is_taken_over(draft, device_key):
            return None
    if writer is not None and device_key is not None \
            and writer != device_key:
        return taken_over_response()
    if device_key is None:
        # A client older than #388, as before.
        return jsonify({
            "error": "Streaming session is not in recording state"}), 400
    stopped_here = (
        recording_pieces.ended_by_its_writer(draft, memory, device_key)
        or draft is not None and draft.streaming_status == "finalizing")
    if stopped_here:
        body = {"message": "Finalization started"}
        if draft is not None:
            body["draft_id"] = draft.id
            body["total_chunks"] = (draft.streaming_end_index
                                    or draft.streaming_total_chunks)
        elif memory.node_id is not None:
            body["node_id"] = memory.node_id
        return jsonify(body), 200
    words = "This recording was ended in another tab or on another device."
    if how not in (recording_pieces.DISCARDED, recording_pieces.DELETED):
        words += " What you said is kept on Loore."
    body = {"error": words, "code": "session_ended"}
    if memory is not None and memory.node_id is not None:
        body["node_id"] = memory.node_id
    return jsonify(body), 409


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
    draft = _own_session(session_id)
    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404

    # A live session belongs to the tab recording it: its own batching
    # and finalize transcribe these chunks (#320).
    if session_is_live(draft):
        return jsonify({
            "error": "This recording is still in progress in another tab",
            "code": "session_live",
        }), 409

    # Kept for the person without a word going to a model, until they take
    # it up (recording_pieces.allowed_now): a claim does that.
    held_response = (jsonify({
        "error": "Continue this recording first.",
        "code": "recording_held",
    }), 409)
    if recording_pieces.allowed_now(draft).held:
        return held_response
    recording_pieces.ensure_memory(draft).text_asked_at = datetime.utcnow()
    db.session.commit()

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
        HELD, NOT_TRANSCRIBED_TEXT, kept_from_ai,
    )
    kept = kept_from_ai(draft, stored_chunks)
    if kept:
        db.session.commit()
        if kept == HELD:    # since a moment ago
            return held_response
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

    ``?recording=1&device_key=...``: asked by the page or app that is
    recording it, which only looks. A laptop that was closed for a minute
    asks before its recording counts as live again, and must not end it.

    ``live``: somebody records it, so a form lets go of it (#320). Not said
    to a form that waits for the text while only pieces come in that were
    still on their way (recording_pieces.text_is_awaited): they become part
    of its text, which is complete once none has come for a while.
    """
    draft = _own_session(session_id)
    if not draft:
        # The stream that told a page of its reply removes the row, also
        # when the page was offline and never heard it.
        return jsonify({"error": "Streaming session not found",
                        **call_recording.saved_as(session_id,
                                                  current_user.id)}), 404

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
    by_its_recorder = (request.args.get("recording") == "1"
                       and not is_taken_over(draft, request_device_key()))
    if (draft.streaming_status == 'recording'
            and not live and not by_its_recorder
            and chunks and pending_count == 0):
        draft = _complete_left_behind(draft, chunks)
        if draft is None:
            return jsonify({"error": "Streaming session not found"}), 404

    status_data = {
        "session_id": session_id,
        "draft_id": draft.id,
        "streaming_status": draft.streaming_status,
        "streaming_mime_type": draft.streaming_mime_type,
        "total_chunks": draft.streaming_total_chunks,
        "completed_chunks": completed_count,
        "failed_chunks": failed_count,
        "chunks": chunk_statuses,
        # A form that asks for one without a text gets its own words, if there
        # are any: the person had taken them out.
        "content": (text_left_behind(draft, chunks)
                    if draft_forms.is_sound_alone(draft)
                    else draft.get_content()),
        "live": live and not recording_pieces.text_is_awaited(
            recording_pieces.memory_of(current_user.id, session_id)),
        # Asked anew with the text: they can have become stricter since the
        # form was offered the recording.
        "recorded": recorded_for_form(draft, current_user),
    }
    status_data.update(call_recording.stop_fields(draft))
    # Same field the SSE all_complete event carries: the frontend's polling
    # fallback (iOS drops SSE when backgrounded) needs it too, or it treats
    # a skipped reply as "no server-side chain" and saves the entry again.
    if (draft.streaming_warning
            and draft.streaming_warning != call_recording.CLOSED_QUIETLY):
        status_data["warning"] = draft.streaming_warning
        entry_id = call_recording.refused_entry(draft)
        if entry_id:
            status_data["user_node_id"] = entry_id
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
    - only_stricter: optional, the names of those that weren't chosen for this
      recording but are the form's that takes it up ("Recover"): each counts
      only where it is stricter than what the recording has now

    Returns both as the draft has them now; 404 once the recording is an
    entry or was discarded.
    """
    data = request.get_json(silent=True)
    settings, invalid = (chosen_settings(data) if isinstance(data, dict)
                         else (None, "Invalid settings"))
    if invalid:
        return jsonify({"error": invalid}), 400
    # Locked: of two devices' choices the second one sees the first.
    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id,
    ).with_for_update().first()
    if not draft:
        return jsonify({"error": "Streaming session not found"}), 404
    only_stricter = data.get("only_stricter")
    if isinstance(only_stricter, list):
        settings = only_where_stricter(draft, settings, only_stricter)
    store_settings(draft, settings, current_user)
    db.session.commit()
    return jsonify({"privacy_level": draft.privacy_level,
                    "ai_usage": draft.ai_usage}), 200


def _complete_left_behind(draft, chunks):
    """Mark a recording that was left behind as completed, all its *chunks*
    done: asked again under the draft row's lock, since a chunk or a claim
    may have come in since they were read; then it stays open, and the next
    poll looks again. From here on it takes no more audio: what still comes
    gets a recording of its own (utils/recording_pieces). Returns the draft
    as it is now, or None when it is gone.

    The text is put together from the chunks here: the draft's own copy may
    be a moment older (a batch writes it after its chunks), and doesn't say
    which audio has no text."""
    from backend.utils.encryption import encrypt_content
    draft_id = draft.id
    text = text_left_behind(draft, chunks)
    content = encrypt_content(text) if text else None
    completed_count = sum(1 for c in chunks if c.status == "completed")
    chunk_count = len(chunks)
    try:
        draft = recording_pieces.locked_draft(draft_id)
    except SessionBusy:
        return db.session.get(Draft, draft_id)
    if (draft is not None and draft.streaming_status == "recording"
            and not session_is_live(draft)
            and _chunk_count(draft.session_id) == chunk_count):
        draft.streaming_status = "completed"
        draft.streaming_completed_chunks = completed_count
        if content is not None:
            draft_forms.put_transcript(draft, encrypted=content)
        recording_pieces.close(draft)
    db.session.commit()
    return draft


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
    draft = _own_session(session_id) if device_key is not None else None
    if draft is not None:
        # Locked, so no claim slips in between the check and the release.
        try:
            draft = recording_pieces.locked_draft(draft.id)
        except SessionBusy:
            return session_busy_response()
        if draft is not None and is_taken_over(draft, device_key):
            db.session.rollback()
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


def _saved_before(session_id, data):
    """(key, answer): the key of this press of Send, taken
    (send_once.begin), and the route's answer when an earlier request of the
    same press has saved the entry, else None."""
    send_key, saved = send_once.begin(**send_once.recorded(data, session_id))
    if saved is None:
        return send_key, None
    root_id = (send_once.agentic_root_id(saved, data.get("parent_id"))
               if data.get("agentic") else None)
    return send_key, _finish_session_entry(
        session_id, saved, data, send_key, root_id, data.get("model"))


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


# When a form may save a recording as an entry. "failed": its last job gave
# up; what it has of text and audio is the person's all the same, and nothing
# else will end it.
_CAN_BE_SAVED = ("completed", "finalizing", "failed")


def _close_for_saving(session_id, send_key):
    """Close the recording that is about to become an entry
    (recording_pieces.close). Commits, which gives the key of this press of
    Send back (send_once.hold). (its draft as it is now, None), or (None, the
    answer) when it is gone or was taken up again since the caller read
    it."""
    draft = _own_session(session_id)
    try:
        draft = draft and recording_pieces.locked_draft(draft.id)
    except SessionBusy:
        return None, session_busy_response()
    if draft is not None:
        if draft.streaming_status not in _CAN_BE_SAVED:
            db.session.rollback()
            return None, (jsonify({
                "error": "Streaming session is not complete"}), 400)
        recording_pieces.close(draft)
        db.session.commit()
        draft = _own_session(session_id)
    if draft is None:
        return None, _no_recording_to_save(session_id, send_key)
    return draft, None


def _no_recording_to_save(session_id, send_key):
    if send_key is not None:
        return _recording_closed_response(session_id)
    return jsonify({"error": "Streaming session not found"}), 404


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
    send_key, answer = _saved_before(session_id, data)
    if answer is not None:
        return answer

    draft = Draft.query.filter_by(
        session_id=session_id,
        user_id=current_user.id
    ).first()

    if not draft:
        return _no_recording_to_save(session_id, send_key)

    if draft.streaming_status not in _CAN_BE_SAVED:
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
    privacy_level, ai_usage = recording_pieces.settings_now(draft)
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

    # From here on the recording takes no more audio: a chunk being stored
    # now finishes first and its file moves with the rest; one that comes
    # later gets a recording of its own (utils/recording_pieces), and is
    # never added to an entry that is already there.
    draft, err = _close_for_saving(session_id, send_key)
    if err is not None:
        return err
    if send_key is not None:
        # The key was free for a moment: another request of this press may
        # have saved the entry in it.
        send_key, answer = _saved_before(session_id, data)
        if answer is not None:
            return answer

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
