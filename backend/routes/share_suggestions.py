"""Share suggestions (docs/SHARE-SUGGESTIONS.md; dark behind
SHARE_SUGGEST_V1): Loore looks, when asked, through the person's private
writing for something to give. The work is in utils/share_looks.py.

Every route answers 404 to whoever does not have the feature, and serves
the signed-in person's own rows only. Nothing here publishes anything.
"""
from functools import wraps

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.utils import share_looks as looks
from backend.utils.request_size import LONG_TEXT_MAX_BODY_BYTES, body_limit

share_suggestions_bp = Blueprint("share_suggestions", __name__)


def _mine(view):
    """Signed in, with the feature; a refusal is its sentence."""
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not looks.suggestions_available(current_user):
            return jsonify({"error": "Not found"}), 404
        try:
            return view(*args, **kwargs)
        except looks.ShareLookError as e:
            db.session.rollback()
            return jsonify({"error": e.message, "code": e.code}), e.status
    return wrapped


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@share_suggestions_bp.route("", methods=["GET"])
@_mine
def page():
    return jsonify(looks.page_json(current_user)), 200


@share_suggestions_bp.route("/looks", methods=["POST"])
@_mine
def start_look():
    data = _body()
    node_id = data.get("node_id")
    if node_id is not None and (isinstance(node_id, bool)
                                or not isinstance(node_id, int)):
        return jsonify({"error": "node_id must be a number"}), 400
    look = looks.start_look(current_user, node_id,
                            data.get("everything") is True)
    return jsonify(looks.look_json(look)), 202


@share_suggestions_bp.route("/looks/<int:look_id>", methods=["GET"])
@_mine
def look_state(look_id):
    """What the page asks while Loore looks: its state and numbers."""
    return jsonify(looks.look_json(
        looks.own_look(current_user, look_id))), 200


@share_suggestions_bp.route("/looks/<int:look_id>/stop", methods=["POST"])
@_mine
def stop_look(look_id):
    return jsonify(looks.look_json(
        looks.stop_look(current_user, look_id))), 200


@share_suggestions_bp.route("/put-away", methods=["GET"])
@_mine
def put_away_list():
    looks.tidy(current_user.id)
    return jsonify({"suggestions": looks.found(current_user.id,
                                               "put_away")}), 200


@share_suggestions_bp.route("/<int:suggestion_id>", methods=["GET"])
@_mine
def suggestion(suggestion_id):
    return jsonify(looks.suggestion_json(current_user, suggestion_id)), 200


@share_suggestions_bp.route("/<int:suggestion_id>/text", methods=["PUT"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@_mine
def save_text(suggestion_id):
    return jsonify(looks.save_piece(current_user, suggestion_id,
                                    _body().get("text"))), 200


@share_suggestions_bp.route("/<int:suggestion_id>/keep", methods=["POST"])
@_mine
def keep(suggestion_id):
    draft = looks.keep(current_user, suggestion_id)
    return jsonify({"share_draft_id": draft.id}), 200


@share_suggestions_bp.route("/<int:suggestion_id>/put-away",
                            methods=["POST"])
@_mine
def put_away(suggestion_id):
    looks.move(current_user, suggestion_id, "put_away")
    return jsonify({"state": "put_away"}), 200


@share_suggestions_bp.route("/<int:suggestion_id>/bring-back",
                            methods=["POST"])
@_mine
def bring_back(suggestion_id):
    looks.move(current_user, suggestion_id, "new")
    return jsonify({"state": "new"}), 200
