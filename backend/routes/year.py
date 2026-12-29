"""Your year (YEAR_V1, A.232; docs/YOUR-YEAR.md): the person's own routes.
Every one answers 404 while the setting is off, and reads only the account
that is signed in. Here a year is made at the press of its button, and a
session at the press of another; the years Loore makes by itself begin in
utils/year_ahead."""
import logging
from functools import wraps

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import Node, YearReview
from backend.utils import year_entries as ye
from backend.utils import year_page as yp
from backend.utils.timefmt import iso_utc

logger = logging.getLogger(__name__)

year_bp = Blueprint("year", __name__)

OTHER_YEAR = ("Loore is making your look back on {year} right now, and makes "
              "one at a time. Start this one when that one is done.")
GONE = "This look back is no longer there. Load the page again."


@year_bp.errorhandler(yp.YearBusy)
def busy(_error):
    return jsonify({"error": yp.BUSY, "code": "year_busy"}), 503


def _on(view):
    """404 while YEAR_V1 is off, and for a year that has not begun."""
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        year = kwargs.get("year")
        if not yp.enabled() or (year is not None and not (
                1970 < year <= ye.now_local(current_user).year)):
            return jsonify({"error": "Not found"}), 404
        return view(*args, **kwargs)
    return wrapped


def _run_json(row):
    """The making the page speaks of. One that Loore began by itself and
    that failed is none of the person's business."""
    message = None
    if row is not None and row.state == "failed":
        message = yp.failure_message(row)
    if row is None or row.state == "done" or (
            row.state == "failed" and message is None):
        return None
    return {"state": row.state, "step": row.step, "error": row.error,
            "in_advance": row.by_itself, "long": row.work is not None,
            "message": message,
            "started_at": iso_utc(row.created_at)}


def _session_json(row):
    """Where the session started from this year goes on, or None."""
    from backend.routes.cohort import _open_paths
    from backend.utils.cohort import thread_path
    root = db.session.get(Node, row.session_node_id) \
        if row.session_node_id else None
    if root is None or root.deleted_at is not None \
            or root.user_id != row.user_id:
        return None
    tip_id, _ = thread_path(root.id, row.user_id)
    tip = db.session.get(Node, tip_id) if tip_id else None
    return {"open": _open_paths(tip, root)} if tip is not None else None


def _model_name(model_id):
    """The name the apps show for a model, also one no longer offered."""
    return (current_app.config["SUPPORTED_MODELS"].get(model_id)
            or {}).get("display_name", model_id)


def _review_json(row, latest):
    return {"id": row.id, "made_at": iso_utc(row.finished_at),
            "model": _model_name(row.model_id),
            "in_advance": row.by_itself,
            "latest": latest, "session": _session_json(row),
            **yp.shown(current_user, row)}


def _page(year, version=None):
    from backend.utils.privacy import account_allows_ai
    from backend.utils.year_making import YearFailed, is_long, model_for
    run = yp.settle(yp.newest(current_user.id, year))
    done = yp.finished(current_user.id, year)
    row = done[-1] if done else None
    if version is not None:
        row = next((r for r in done if r.id == version), None)
        if row is None:
            return None
    span = ye.span(current_user, year)
    model, chosen, long = None, False, False
    try:
        model_id = model_for(current_user)
        long = is_long(current_user, year, model_id)
        model = _model_name(model_id)
        chosen = current_user.preferred_model == model_id
    except YearFailed:
        pass
    return {
        "year": year,
        "kind": span["kind"],
        "since": span["since"].isoformat() if span["since"] else None,
        # Imported files not read because many carry the same day.
        "files_left_out": ye.files_left_out(current_user, year),
        "ai_off": not account_allows_ai(current_user),
        "model": model,
        "model_chosen": chosen,
        # Read in several parts: it takes longer and costs more.
        "long": long,
        "can_voice": bool(current_user.has_voice_mode),
        "run": _run_json(run),
        # What the newest version has not read; the page then offers to
        # look back again.
        "added": yp.added_since(current_user, done[-1]) if done else 0,
        "review": _review_json(row, row is done[-1]) if row else None,
        "versions": [{"id": r.id, "made_at": iso_utc(r.finished_at)}
                     for r in reversed(done)],
    }


@year_bp.route("", methods=["GET"])
@_on
def current():
    """The year the page opens at."""
    return jsonify({"year": ye.current_year(current_user)}), 200


@year_bp.route("/<int:year>", methods=["GET"])
@_on
def get_year(year):
    page = _page(year, request.args.get("version", type=int))
    if page is None:
        return jsonify({"error": "Not found"}), 404
    return jsonify(page), 200


@year_bp.route("/<int:year>/start", methods=["POST"])
@_on
def start(year):
    """Make the year (again). One run at a time: a second press answers
    with the run that goes on, a press for another year with a sentence
    that says which one is being made."""
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import spend_cap_response, user_is_capped
    from backend.utils.subscriptions import refuse_billed_call
    from backend.utils.year_making import YearFailed, model_for
    if not account_allows_ai(current_user):
        return jsonify({"error": yp.FAILURES["ai_off"],
                        "code": "ai_usage_none"}), 403
    refused = refuse_billed_call(current_user)
    if refused is not None:
        return refused
    if user_is_capped(current_user):
        return spend_cap_response(current_user)
    if ye.span(current_user, year)["kind"] == "nothing":
        return jsonify({"error": yp.FAILURES["too_little"],
                        "code": "too_little"}), 409
    try:
        model_for(current_user)
    except YearFailed as e:
        return jsonify({"error": yp.FAILURES[e.code], "code": e.code}), 409
    user_id = current_user.id
    # One of another year that waits for its batch is in nobody's way.
    under_way = YearReview.query.filter(
        YearReview.user_id == user_id,
        YearReview.state.in_(yp.UNDER_WAY),
        db.or_(YearReview.year == year, YearReview.state != "batched"))
    # A run whose worker died makes room first. Then, of two presses at
    # one moment, the second finds the first one's run.
    for running in under_way.all():
        yp.settle(running)
    with yp.changing(user_id):
        running = under_way.order_by(YearReview.id).first()
        other = running and running.year
        if running is None:
            row = YearReview(user_id=user_id, year=year, state="waiting")
            db.session.add(row)
            db.session.flush()
            row_id = row.id
    if other is not None and other != year:
        return jsonify({"error": OTHER_YEAR.format(year=other),
                        "code": "other_year"}), 409
    if other is None:
        _send(user_id, row_id)
    return jsonify(_page(year)), 202


def _send(user_id, row_id):
    """Give the run to the worker, after the row is saved."""
    try:
        changes = {"task_id": yp.send(row_id)}
    except Exception as e:  # noqa: BLE001 - said on the page
        from backend.utils.error_privacy import describe_exception
        logger.error("Year %s not queued: %s", row_id, describe_exception(e))
        changes = {"state": "failed", "error": "stopped"}
    try:
        with yp.changing(user_id):
            YearReview.query.filter_by(id=row_id).update(
                changes, synchronize_session=False)
    except yp.YearBusy:
        # The run is saved and waits: year_page.settle sends it again.
        logger.warning("Year %s: %s not noted", row_id, sorted(changes))


@year_bp.route("/<int:year>", methods=["DELETE"])
@_on
def delete(year):
    """Delete this year with all its versions, for good. The entries stay,
    and a session started from it stays an ordinary session. Loore makes
    no other one of this year by itself."""
    yp.delete(current_user.id, year)
    return jsonify(_page(year)), 200


@year_bp.route("/<int:year>/failed", methods=["DELETE"])
@_on
def close_message(year):
    """The person has read why a making stopped: the message goes. What a
    long year's making had read stays for the next one."""
    with yp.changing(current_user.id):
        failed = YearReview.query.filter_by(
            user_id=current_user.id, year=year, state="failed",
            by_itself=False)
        failed.filter(YearReview.work.is_(None)).delete()
        failed.update({"error": yp.CLOSED})
    return jsonify(_page(year)), 200


@year_bp.route("/reviews/<int:row_id>/sections/<section_id>",
               methods=["PUT"])
@_on
def correct(row_id, section_id):
    """Body: {"own": the person's version, "" for Loore's words back} or
    {"out": true | false}. The answer is the version it was written under;
    a newer one has the correction too (year_page.correct)."""
    data = request.get_json(silent=True) or {}
    changes = {}
    if "own" in data:
        own = data["own"] if isinstance(data["own"], str) else ""
        changes["own"] = own.strip()
        if len(changes["own"]) > yp.MAX_OWN_CHARS:
            return jsonify({"error": "That is too long for one section. "
                            f"Up to {yp.MAX_OWN_CHARS:,} characters fit; "
                            "a longer text can be an entry of its own."
                            }), 422
    if "out" in data:
        changes["out"] = data["out"] is True
    if not changes:
        return jsonify({"error": "Nothing to change"}), 400
    row = yp.correct(current_user, row_id, section_id, **changes)
    newest = row and yp.latest_done(current_user.id, row.year)
    if newest is None:
        return jsonify({"error": GONE}), 404
    return jsonify({"review": _review_json(row, newest.id == row.id)}), 200


@year_bp.route("/reviews/<int:row_id>/entries/<int:node_id>",
               methods=["GET"])
@_on
def entry(row_id, node_id):
    """The entry a quote comes from, which the page opens in place."""
    row = YearReview.query.filter_by(
        id=row_id, user_id=current_user.id, state="done").first()
    found = row and yp.quoted_entry(current_user, row, node_id)
    if not found:
        return jsonify({"error": "This entry is no longer there, or it is "
                        "closed to AI. Load the page again."}), 404
    return jsonify(found), 200


@year_bp.route("/reviews/<int:row_id>/session", methods=["POST"])
@_on
def start_session(row_id):
    """Open the session that goes on from this year: an ordinary one, whose
    first message is the year's question. Body: {"mode": "voice" |
    "text"}. A session that is there is opened, not made again."""
    from backend.utils.privacy import account_allows_ai
    mode = (request.get_json(silent=True) or {}).get("mode") or "text"
    if mode not in ("text", "voice"):
        return jsonify({"error": "mode must be text or voice"}), 400
    if not account_allows_ai(current_user):
        return jsonify({"error": "AI usage is set to None for your "
                        "account, so Loore can't answer in a session. You "
                        "can change it in Account.",
                        "code": "ai_usage_none"}), 403
    if mode == "voice" and not current_user.has_voice_mode:
        return jsonify({"error": "Voice mode is not available on this "
                        "account. Choose text.",
                        "code": "voice_unavailable"}), 403
    mine = YearReview.query.filter_by(
        id=row_id, user_id=current_user.id, state="done")
    row = mine.first()
    session = row and _session_json(row)
    if row is not None and session is None:
        yp.make_session(row, current_user, mode)
        row = mine.first()
        session = row and _session_json(row)
    if row is None:
        return jsonify({"error": GONE}), 404
    if session is None:
        raise yp.YearBusy()
    return jsonify({"mode": mode, **session}), 200
