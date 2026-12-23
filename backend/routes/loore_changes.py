"""What Loore changed by itself in a reply, for the reply's owner (A.242,
LOORE_CHANGES_V1; every route answers 404 while it is off; see
utils/loore_changes).

GET  /api/loore-changes/<reply id>   the changes, as they stand in the
                                     page now
POST /api/loore-changes/<reply id>/<version id>/<number>
     {"action": "take_out" | "change" | "undo", "text": "..."}

Both answer {"changes": [...]}. A reply that is not the caller's answers
404, like one that does not exist; there is no admin path. A POST for lines
that are no longer in the page as Loore wrote them changes nothing: 409
``{"error", "code": "content_changed", "changes"}``.
"""
from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from backend.extensions import db
from backend.models import Node
from backend.utils import loore_changes
from backend.utils.content_base import CONTENT_CHANGED_CODE
from backend.utils.error_privacy import describe_exception
from backend.utils.privacy import can_user_access_node
from backend.utils.request_size import LONG_TEXT_MAX_BODY_BYTES, body_limit

loore_changes_bp = Blueprint("loore_changes", __name__)

CHANGED_SINCE = "This has changed since, so nothing was changed now."


def _own_reply(node_id):
    """The caller's own finished reply, or None."""
    if not loore_changes.enabled():
        return None
    node = db.session.get(Node, node_id)
    if (node is None or not can_user_access_node(node, current_user.id)
            or not loore_changes.nodes_with_changes([node], current_user.id)):
        return None
    return node


@loore_changes_bp.route("/<int:node_id>", methods=["GET"])
@login_required
def list_changes(node_id):
    node = _own_reply(node_id)
    if node is None:
        return jsonify({"error": "Not found"}), 404
    return jsonify(
        {"changes": loore_changes.changes_of(node, current_user.id)}), 200


@loore_changes_bp.route("/<int:node_id>/<int:version_id>/<int:number>",
                        methods=["POST"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@login_required
def act_on_change(node_id, version_id, number):
    node = _own_reply(node_id)
    if node is None:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json(silent=True) or {}
    action, text = data.get("action"), data.get("text")
    if action not in ("take_out", "change", "undo"):
        return jsonify({"error": "Unknown action"}), 400
    if action == "change" and not (isinstance(text, str) and text.strip()):
        return jsonify({"error": "Text is required"}), 400
    try:
        loore_changes.act(node, current_user, version_id, number, action,
                          text=text)
        db.session.commit()
    except LookupError:
        db.session.rollback()
        return jsonify({"error": "Not found"}), 404
    except loore_changes.ChangedSince:
        db.session.rollback()
        return jsonify({
            "error": CHANGED_SINCE, "code": CONTENT_CHANGED_CODE,
            "changes": loore_changes.changes_of(node, current_user.id),
        }), 409
    except Exception as e:  # noqa: BLE001 - nothing was saved
        db.session.rollback()
        current_app.logger.error(
            "A change of Loore's could not be edited: %s",
            describe_exception(e))
        return jsonify({"error": "Couldn't save this. Nothing was changed."}
                       ), 500
    return jsonify(
        {"changes": loore_changes.changes_of(node, current_user.id)}), 200
