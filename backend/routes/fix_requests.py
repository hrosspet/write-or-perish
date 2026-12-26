"""What the signed-in person asked for (FIX_REQUESTS_V1, 404 while off;
docs/FIX-COPIES.md, "What people see"): the list, one request, the private
copy to try a version in, and the answer.

Every route finds the request by the signed-in account, so another
person's is not found, for an admin too.
"""
from datetime import datetime

from flask import Blueprint, abort, current_app, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import FixRequest
from backend.utils import answer_recordings, fix_copies, fix_requests
from backend.utils.fix_copies import CopiesError
from backend.utils.fix_requests import Refused

fix_requests_bp = Blueprint("fix_requests_bp", __name__)


@fix_requests_bp.before_request
def _only_while_on():
    if not fix_requests.enabled():
        abort(404)


@fix_requests_bp.errorhandler(Refused)
def _refused(e):
    return jsonify({"error": str(e), "code": e.code, **e.extra}), e.status


def _own(request_id):
    row = fix_requests.own_request(current_user, request_id)
    if row is None:
        abort(404)
    return row


@fix_requests_bp.route("", methods=["GET"])
@login_required
def list_requests():
    fix_requests.visit(current_user)
    rows = FixRequest.query.filter_by(user_id=current_user.id).order_by(
        FixRequest.state_at.desc(), FixRequest.id.desc()).all()
    return jsonify({"requests": [fix_requests.summary(r) for r in rows]})


@fix_requests_bp.route("/<int:request_id>", methods=["GET"])
@login_required
def get_request(request_id):
    fix_requests.visit(current_user)
    return jsonify({"request": fix_requests.detail(_own(request_id))})


def _state(copy):
    if copy.erased_because and copy.ended_at is None:
        return "erasing"
    return "making" if copy.state == "asking" else copy.state


def _copy_payload(row, copy, said):
    """The person's copy for *row* as the service described it now, with
    what the page around it needs. *said* None: it doesn't answer, and the
    page has what the row knows."""
    from backend.utils.timefmt import iso_utc
    reached, said = said is not None, said or {}
    return {
        "id": copy.id,
        "version_id": copy.version_id,
        "seed": copy.seed,
        "uses_ai": copy.ai,
        "state": _state(copy),
        "reached": reached,
        "step": said.get("step"),
        "own": said.get("own"),
        "ai": said.get("ai"),
        "ended": said.get("reason") if copy.state == "gone" else None,
        "until": iso_utc(fix_requests.ends_at(copy)),
        # Loaded once more when it is gone, so that the browser forgets it.
        "address": said.get("address"),
    }


@fix_requests_bp.route("/<int:request_id>/copy", methods=["GET"])
@login_required
def get_copy(request_id):
    """The person's copy for this request, and whether one can be made
    now. ``possible`` false: the service does not answer, or makes none. A
    copy that lives stays named here also then, with ``reached`` false."""
    row = _own(request_id)
    fix_requests.settle_copy(current_user)
    copy = fix_requests.copy_of(current_user.id, row.id)
    if copy is not None and copy.erased_because == "unmade":
        copy = None     # they were told that it couldn't be made
    answer = {"copy": None,
              # One copy a person: making one here erases this one.
              "other": None if copy
              else fix_requests.copy_elsewhere(current_user.id, row.id),
              "erased_because": None if copy
              else fix_requests.erased_because(row, current_user),
              "possible": True, "room": None,
              "frame_src": current_app.config.get("FIX_COPIES_FRAME_SRC"),
              # The one company the copy can reach.
              "provider": fix_requests.provider_of(current_user),
              "own_entries": fix_requests.own_entries_on()}
    try:
        if copy is not None:
            answer["copy"] = _copy_payload(row, copy, None)
            answer["copy"] = _copy_payload(row, copy, fix_requests.look(copy))
        if request.args.get("room") != "0":
            answer["room"] = fix_copies.room(timeout=4)
    except CopiesError as e:
        current_app.logger.warning("Copies not reachable: %s", e.code)
        answer["possible"] = False
    return jsonify(answer)


@fix_requests_bp.route("/<int:request_id>/copy", methods=["POST"])
@login_required
def make_copy(request_id):
    row = _own(request_id)
    data = request.get_json(silent=True) or {}
    copy, said = fix_requests.make_copy(
        current_user, row, data.get("version_id"), data.get("seed"))
    return jsonify({"copy": _copy_payload(row, copy, said)}), 202


@fix_requests_bp.route("/<int:request_id>/copy", methods=["DELETE"])
@login_required
def erase_copy(request_id):
    """``erased`` is said only once the service has looked and found
    nothing. ``reached`` false: it doesn't answer, and is asked in the
    background until it does."""
    row = _own(request_id)
    copy = fix_requests.copy_of(current_user.id, row.id)
    erased, reached = (True, True) if copy is None \
        else fix_requests.erase_now(copy)
    return jsonify({"erased": erased, "reached": reached})


@fix_requests_bp.route("/<int:request_id>/copy/ticket", methods=["POST"])
@login_required
def copy_ticket(request_id):
    """A way in for one use: to enter the copy, or to bring one's own
    entries (``{"for": "enter" | "bring"}``). None for a copy the account's
    settings no longer allow."""
    copy = fix_requests.copy_of(current_user.id, _own(request_id).id)
    purpose = (request.get_json(silent=True) or {}).get("for")
    if purpose not in ("enter", "bring"):
        raise Refused("Unknown ticket.", 400, "for")
    why = fix_requests.settle_copy(current_user)
    if why:
        gone = copy is None or copy.ended_at is not None
        raise Refused("This copy has been erased." if gone
                      else "This copy is being erased.", 410,
                      "gone" if gone else "erasing", erased_because=why)
    if copy is None:
        raise Refused("This copy has been erased.", 410, "gone")
    if purpose == "bring" and copy.seed != "own":
        raise Refused("This copy takes no entries.", 409, "seed")
    if purpose == "bring":
        fix_requests.refuse_own_entries()
    try:
        ticket = fix_copies.ticket(copy.service_id, purpose,
                                   copy.version.path)
    except CopiesError as e:
        if e.code in ("gone", "unknown"):
            raise Refused("This copy has been erased.", 410, "gone")
        if e.code == "not_ready":
            raise Refused("The copy isn't ready yet.", 409, "not_ready")
        raise fix_requests.refusal_of(e)
    if purpose == "enter" and copy.entered_at is None:
        copy.entered_at = datetime.utcnow()
        db.session.commit()
    return jsonify({"url": ticket["url"]})


@fix_requests_bp.route("/<int:request_id>/recordings", methods=["GET"])
@login_required
def left_recordings(request_id):
    """What the person dictated for an answer here and never sent."""
    rows = answer_recordings.left(current_user.id, _own(request_id).id)
    return jsonify({"recordings": [
        {"session_id": row.session_id} for row in rows]})


@fix_requests_bp.route("/<int:request_id>/answer", methods=["POST"])
@login_required
def answer(request_id):
    row = _own(request_id)
    data = request.get_json(silent=True) or {}
    text = data.get("text")
    fix_requests.answer(row, data.get("version_id"), data.get("answer"),
                        text if isinstance(text, str) else "")
    return jsonify({"request": fix_requests.detail(row)})
