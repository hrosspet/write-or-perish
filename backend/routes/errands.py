"""Errands (ERRANDS_V1, A.240; docs/ERRANDS.md): the person's own routes.
Every one answers 404 while errands are off for the account, and for an
errand that isn't theirs. Only POST /<id>/send lets anything out, and it
sends the text it is given, word for word."""
from functools import wraps

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import Node
from backend.utils import errands
from backend.utils.proposals import is_own_live_proposal

errands_bp = Blueprint("errands", __name__)


@errands_bp.errorhandler(errands.Refused)
def refused(error):
    db.session.rollback()
    return jsonify({"error": error.message, "code": error.code,
                    **error.more}), error.status


def _not_found():
    return jsonify({"error": "Not found"}), 404


def _on(view):
    """404 while errands are off for this account; ``errand_id`` in the
    address becomes the person's own errand."""
    @wraps(view)
    @login_required
    def wrapped(errand_id=None, **kwargs):
        if not errands.enabled_for(current_user):
            return _not_found()
        if errand_id is not None:
            kwargs["errand"] = errands.own(current_user, errand_id)
            if kwargs["errand"] is None:
                return _not_found()
        return view(**kwargs)
    return wrapped


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _shown(errand, status=200):
    errand = errands.own(current_user, errand.id)
    return (jsonify(errands.view(errand)), status) if errand else _not_found()


def _offer():
    """The reply named in the request, when it holds an offer to them."""
    node_id = _body().get("node_id")
    node = db.session.get(Node, node_id) if isinstance(node_id, int) else None
    return node if is_own_live_proposal(
        node, current_user.id, errands.OFFER_LABEL) else None


@errands_bp.route("", methods=["POST"])
@_on
def write_note():
    """"Write the note" under an offer."""
    node = _offer()
    if node is None:
        return _not_found()
    return _shown(errands.write(current_user, node), 201)


@errands_bp.route("/aside", methods=["POST"])
@_on
def set_aside():
    """"Not now" under an offer."""
    node = _offer()
    if node is None or errands.of_offer(node.id) is not None:
        return _not_found()
    errands.set_aside(node)
    return jsonify({"ok": True}), 200


@errands_bp.route("/<int:errand_id>", methods=["GET"])
@_on
def get_errand(errand):
    errands.seen(errand)
    return _shown(errand)


@errands_bp.route("/<int:errand_id>", methods=["PUT"])
@_on
def edit_note(errand):
    """What the person changed in the note, saved while they write."""
    data = _body()
    errands.edit(errand, data.get("text"), data.get("hers"))
    return _shown(errand)


@errands_bp.route("/<int:errand_id>", methods=["DELETE"])
@_on
def delete_errand(errand):
    errands.remove(errand)
    return jsonify({"ok": True}), 200


@errands_bp.route("/<int:errand_id>/retry", methods=["POST"])
@_on
def write_note_again(errand):
    errands.write_again(current_user, errand)
    return _shown(errand)


@errands_bp.route("/<int:errand_id>/answers", methods=["POST"])
@_on
def answer_questions(errand):
    errands.answer(current_user, errand, _body().get("answers"))
    return _shown(errand)


@errands_bp.route("/<int:errand_id>/send", methods=["POST"])
@_on
def send(errand):
    text = _body().get("text")
    errands.send(current_user, errand, text if isinstance(text, str) else "")
    return _shown(errand)


@errands_bp.route("/<int:errand_id>/stop", methods=["POST"])
@_on
def stop(errand):
    if errand.state == "writing":
        errands.stop(errand)
        return jsonify({"ok": True, "gone": True}), 200
    errands.stop(errand)
    return _shown(errand)


@errands_bp.route("/<int:errand_id>/again", methods=["POST"])
@_on
def send_again(errand):
    missing = _body().get("missing")
    return _shown(errands.again(
        errand, missing if isinstance(missing, str) else ""), 201)


@errands_bp.route("/<int:errand_id>/fine", methods=["POST"])
@_on
def fine(errand):
    errands.fine(errand)
    return _shown(errand)
