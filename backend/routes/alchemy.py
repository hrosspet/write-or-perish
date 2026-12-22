"""Alchemical Mode (A.230; docs/ALCHEMICAL-MODE.md, "HTTP"): the page of a
walk through a book, the start of a meeting, and a person's own material.

Every route answers 404 to a person who is not let in, and to one who
names another person's walk, step or material. A refusal answers
``{"error": <code or sentence>, "text": <sentence for the page>}``.
Nothing here logs a book's title or anybody's words: ids only.
"""
import functools
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import AlchemySource, AlchemyStep, Node
from backend.utils import alchemy, alchemy_instructions, alchemy_own
from backend.utils.alchemy import AlchemyRefused
from backend.utils.alchemy_guide import form_for
from backend.utils.alchemy_meeting import TOO_LARGE_TEXT
from backend.utils.error_privacy import describe_exception
from backend.utils.llm_nodes import (
    TooManyReplies, ai_usage_refused_response, create_llm_placeholder,
    pick_model_for_generation, read_only_model_refusal,
    read_only_model_response,
)
from backend.utils.placeholders import UserExportValidationError
from backend.utils.privacy import validate_ai_usage
from backend.utils.request_size import (
    DEFAULT_MAX_BODY_BYTES, LONG_TEXT_MAX_BODY_BYTES, body_limit,
)
from backend.utils.thread_size import ThreadTooLong, reply_skipped_fields
from backend.utils.timefmt import iso_utc

alchemy_bp = Blueprint("alchemy_bp", __name__)

STEP_STATES = ("set_aside", "met")


def for_those_let_in(view):
    """Signed in and let in, else 404. A refusal keeps nothing the view
    wrote."""
    @functools.wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not alchemy.alchemy_allowed(current_user):
            return jsonify({"error": "Not found"}), 404
        try:
            return view(*args, **kwargs)
        except AlchemyRefused as e:
            db.session.rollback()
            return jsonify({"error": e.code or e.message,
                            "text": e.message}), e.status
    return wrapped


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _text(data, name, most, what):
    """A text field of *data* that may be missing (None) or empty."""
    value = data.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise AlchemyRefused("Unknown change.")
    value = value.strip()
    if len(value) > most:
        raise AlchemyRefused(f"{what}: at most {most:,} characters.")
    return value


def _about_me(data):
    return _text(data, "about_me", alchemy.ABOUT_ME_MAX,
                 "That is long for Loore to keep in mind")


def _path_or_404(path_id):
    path = alchemy.path_of(current_user.id, path_id)
    if path is None:
        raise AlchemyRefused("Not found", 404)
    return path


def _offered(path):
    return alchemy.source_offered(path.source, current_user)


def _path_answer(path):
    """The walk as the page shows it, or null when its book is not offered
    any more (its words are not shown then either)."""
    return alchemy.path_payload(path) if _offered(path) else None


# ── The page ────────────────────────────────────────────────────────────

@alchemy_bp.route("/", methods=["GET"], strict_slashes=False)
@for_those_let_in
def show():
    """The books, and the walk the person is on: the one
    changed last, or the one ``?path=<id>`` names, also an ended one.
    ``paths`` names them all."""
    walks = [p for p in alchemy.paths_of(current_user.id) if _offered(p)]
    wanted = request.args.get("path", type=int)
    path = next((p for p in walks if p.id == wanted),
                next((p for p in walks if p.state != "ended"), None))
    return jsonify({
        "sources": [alchemy.source_payload(s)
                    for s in alchemy.sources_for(current_user)],
        "path": alchemy.path_payload(path) if path is not None else None,
        "paths": [{"id": p.id, "source_id": p.source_id, "state": p.state,
                   "started_at": iso_utc(p.started_at)} for p in walks],
    })


@alchemy_bp.route("/paths", methods=["POST"])
@for_those_let_in
def start_path():
    data = _body()
    source_id = data.get("source_id")
    source = db.session.get(AlchemySource, source_id) if isinstance(
        source_id, int) and not isinstance(source_id, bool) else None
    if not alchemy.source_offered(source, current_user):
        raise AlchemyRefused("Not found", 404)
    if source.status != "ready":
        raise AlchemyRefused("This one is not prepared yet.", 409)
    path = alchemy.start_path(current_user, source, _about_me(data))
    db.session.commit()
    return jsonify({"path": alchemy.path_payload(path)}), 201


@alchemy_bp.route("/paths/<int:path_id>", methods=["PATCH"])
@for_those_let_in
def change_path(path_id):
    """``state``; ``about_me``, what they wrote before the start; ``note``,
    the guide's note for next time. Each may be missing."""
    path = _path_or_404(path_id)
    data = _body()
    about_me = _about_me(data)
    # They change the note as they read it, with names in the place of keys:
    # that can be longer than what the guide may write, up to a fixed end.
    # Without one a note of keys would grow with every save.
    shown = alchemy.note_for_person(path)
    note = _text(data, "note", min(max(alchemy.NOTE_MAX, len(shown)),
                                   alchemy.NOTE_SHOWN_MAX),
                 "That is long for a note")
    if data.get("state") is None and about_me is None and note is None:
        raise AlchemyRefused("Unknown change.")
    if note == shown:
        note = None   # saved as it was: the guide keeps its keys
    if about_me is not None or note is not None:
        alchemy.set_texts(path, about_me, note)
    if data.get("state") is not None:
        alchemy.set_state(path, data["state"])
    db.session.commit()
    return jsonify({"path": _path_answer(path)})


@alchemy_bp.route("/paths/<int:path_id>", methods=["DELETE"])
@for_those_let_in
def delete_path(path_id):
    alchemy.delete_path(_path_or_404(path_id))
    db.session.commit()
    return "", 204


# ── The person's own words beside the book's ────────────────────────────

@alchemy_bp.route("/steps/<int:step_id>", methods=["PATCH"])
@for_those_let_in
def change_step(step_id):
    """``my_words``: the person's words for a passage, "" takes them away.
    ``found_before`` with them: they had found this by themselves.
    ``state``: set aside, or back."""
    step = AlchemyStep.query.filter_by(
        id=step_id, user_id=current_user.id).first()
    path = alchemy.path_of(current_user.id, step.path_id) if step else None
    if path is None:
        raise AlchemyRefused("Not found", 404)
    data = _body()
    state, found = data.get("state"), data.get("found_before")
    words = data.get("my_words")
    if (state not in (None, *STEP_STATES)
            or not isinstance(words, (str, type(None)))
            or not isinstance(found, (bool, type(None)))
            or not {"state", "my_words", "found_before"} & set(data)):
        raise AlchemyRefused("Unknown change.")
    if found is not None:
        step.found_before = found
    if "my_words" in data:
        words = alchemy_instructions.one_line(words)
        if len(words) > alchemy.MY_WORDS_MAX:
            raise AlchemyRefused(
                "That is long for one instruction: at most "
                f"{alchemy.MY_WORDS_MAX:,} characters.")
        alchemy_instructions.set_words(current_user, path, step, words)
        path.updated_at = datetime.utcnow()
        if not words:
            step.found_before = False
        if step.state != "trying":
            step.state = "mine" if words else "met"
    if state == "set_aside":
        step.state = "set_aside"
    elif state == "met":
        alchemy.bring_back(step)
    db.session.commit()
    return jsonify({"step": {
        "step_id": step.id, "state": step.state,
        "my_words": step.my_words or "", "found_before": step.found_before}})


# ── A meeting in Text ───────────────────────────────────────────────────

@alchemy_bp.route("/paths/<int:path_id>/meet", methods=["POST"])
@for_those_let_in
def meet(path_id):
    """Start a meeting: a private thread under the guide's prompt with the
    person's first words, and the reply to them. ``thread_id`` is the
    thread's first entry, ``node_id`` the person's own, ``task_node_id``
    the reply being written. The entry is kept when the reply cannot be
    started (the month's allowance, no subscription): the answer says why,
    as POST /textmode/start does."""
    path = _path_or_404(path_id)
    alchemy.meeting_ready(current_user, path)
    data = _body()
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        raise AlchemyRefused("Write something first.")
    ai_usage = data.get("ai_usage") or current_user.default_ai_usage
    if not validate_ai_usage(ai_usage) or ai_usage == "none":
        return ai_usage_refused_response()
    model_id = pick_model_for_generation(None, current_user)
    refused = read_only_model_refusal(model_id)
    if refused is not None:
        return read_only_model_response(refused)
    if form_for(path.source, model_id) is None:
        raise AlchemyRefused(TOO_LARGE_TEXT, 409, "too_large")

    entry = alchemy.start_meeting(current_user.id, path, ai_usage)
    first, tip = _write_entry(content, entry.id, ai_usage)
    answer = {"thread_id": entry.id, "node_id": first.id,
              "task_node_id": None}

    from backend.utils.spend import spend_capped_fields, user_is_capped
    from backend.utils.subscriptions import subscription_required_fields
    skipped = (spend_capped_fields(current_user)
               if user_is_capped(current_user)
               else subscription_required_fields(current_user))
    if skipped:
        db.session.commit()
        return jsonify({**answer, **skipped}), 202
    try:
        reply, _ = create_llm_placeholder(
            tip.id, model_id, current_user.id, ai_usage=ai_usage,
            source_mode="textmode")
    except UserExportValidationError as e:
        db.session.commit()
        current_app.logger.warning(
            "alchemy meet: reply skipped for node %s: %s", first.id,
            describe_exception(e))
        return jsonify({**answer, "llm_error": str(e)}), 202
    except (ThreadTooLong, TooManyReplies) as e:
        db.session.commit()
        return jsonify({**answer, **reply_skipped_fields(e)}), 202
    db.session.commit()
    return jsonify({**answer, "task_node_id": reply.id}), 202


def _write_entry(content, parent_id, ai_usage):
    """(first part, last part) of the person's entry: one above the
    per-node cap is split into a chain, as everywhere."""
    from backend.utils.node_split import (
        split_node_into_chain, split_text_at_cap,
    )
    from backend.utils.tokens import approximate_token_count
    segments = split_text_at_cap(content)
    first = Node(
        user_id=current_user.id, human_owner_id=current_user.id,
        parent_id=parent_id, node_type="user", privacy_level="private",
        ai_usage=ai_usage, token_count=approximate_token_count(segments[0]))
    first.set_content(segments[0])
    db.session.add(first)
    db.session.flush()
    parts = split_node_into_chain(first, segments=segments)
    return first, (parts[-1] if parts else first)


# ── A person's own material ─────────────────────────────────────────────

@alchemy_bp.route("/sources", methods=["POST"])
@body_limit(DEFAULT_MAX_BODY_BYTES, form=LONG_TEXT_MAX_BODY_BYTES)
@for_those_let_in
def upload_source():
    """A PDF, Markdown or text file with its ``title`` and ``author``. It is
    read and cut into passages here; no model gets it before they ask."""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        raise AlchemyRefused(alchemy_own.NOT_TEXT)
    text, title, author = alchemy_own.read_upload(upload)
    name = upload.filename.replace("\\", "/").split("/")[-1]
    source = alchemy_own.add_source(
        current_user, text,
        " ".join((request.form.get("title") or "").split()) or title
        or name.rsplit(".", 1)[0],
        " ".join((request.form.get("author") or "").split()) or author)
    db.session.commit()
    return _source_answer(source), 201


def _source_answer(source):
    return jsonify({"source": alchemy_own.payload(source, current_user)})


@alchemy_bp.route("/sources/<int:source_id>", methods=["GET"])
@for_those_let_in
def show_source(source_id):
    return _source_answer(alchemy_own.own_source(current_user, source_id))


@alchemy_bp.route("/sources/<int:source_id>/prepare", methods=["POST"])
@for_those_let_in
def prepare_source(source_id):
    """Start the background job, or let the one that runs go on. Refused
    when it would take more than what is left of the month's allowance."""
    from backend.utils.spend import spend_cap_response, user_is_capped
    from backend.utils.subscriptions import refuse_billed_call
    alchemy_own.own_source(current_user, source_id)
    refused = refuse_billed_call(current_user)
    if refused is not None:
        return refused
    if user_is_capped(current_user):
        return spend_cap_response(current_user)
    source, mark = alchemy_own.begin(current_user, source_id)
    db.session.commit()
    if mark is not None:
        from backend.tasks.alchemy import send_job
        try:
            send_job(source_id, mark)
        except Exception as e:  # noqa: BLE001 - the beat sends it again
            current_app.logger.error(
                "Own material %s: the job was not sent: %s", source_id,
                describe_exception(e))
    return _source_answer(source), 202


@alchemy_bp.route("/sources/<int:source_id>", methods=["DELETE"])
@for_those_let_in
def delete_source(source_id):
    alchemy_own.delete_source(
        alchemy_own.own_source(current_user, source_id, lock=True))
    db.session.commit()
    return "", 204
