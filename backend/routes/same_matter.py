"""Other entries that seem to be about the same as one that was just deleted
or set to AI usage None (A.243, SPEAKS_OF_IT_V1; both routes answer 404 while
it is off; see utils/same_matter).

GET  /api/same-matter/<id>        {"ids": [...], "replies": how many of
                                   them are Loore's, "more": bool}
POST /api/same-matter/<id>/look   {"ids": [...]} -> {"items": [...],
                                   "pages": [...]}

Only for the person's own entry that is taken back; every other one answers
404, like one that does not exist. The ids of the second go in the body, so
that no access log says which entries are alike.
"""
from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import Node
from backend.utils import same_matter
from backend.utils.privacy import can_user_edit_node

same_matter_bp = Blueprint("same_matter", __name__)


def _taken_back(node_id):
    if not same_matter.enabled():
        return None
    node = db.session.get(Node, node_id)
    if (node is None or not can_user_edit_node(node, current_user.id)
            or not same_matter.is_taken_back(node)):
        return None
    return node


@same_matter_bp.route("/<int:node_id>", methods=["GET"])
@login_required
def find(node_id):
    node = _taken_back(node_id)
    if node is None:
        return jsonify({"error": "Not found"}), 404
    return jsonify(same_matter.find(node, current_user)), 200


@same_matter_bp.route("/<int:node_id>/look", methods=["POST"])
@login_required
def look(node_id):
    node = _taken_back(node_id)
    if node is None:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json(silent=True)
    ids = data.get("ids") if isinstance(data, dict) else None
    if (not isinstance(ids, list) or len(ids) > same_matter.MAX_SHOWN
            or not all(type(i) is int for i in ids)):
        return jsonify({"error": "Invalid ids"}), 400
    return jsonify({
        "items": same_matter.look(node, current_user, ids),
        "pages": same_matter.pages_of(current_user),
    }), 200
