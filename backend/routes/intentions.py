"""The Intentions page's own actions (INTRODUCTIONS_V1, off by default; the
contract, field by field, is in docs/INTRODUCTIONS.md, "Server interface").
Every route answers 404 where Introductions is not available to the
account. The document itself is read and edited as before, through
/api/artifacts/intentions.

Every change answers with the page's new state, the document included, so
that the page always shows what the server holds. One made on an entry
that is no longer as the page showed it saves nothing and answers 409
``content_changed`` (utils/content_base).
"""
from functools import wraps

from flask import Blueprint, jsonify, request
from flask_login import current_user

from backend.extensions import db
from backend.models import UserArtifact
from backend.utils import intention_page as page
from backend.utils import intention_publishing as publishing
from backend.utils import introduction_jobs as jobs
from backend.utils.content_base import content_changed_response
from backend.utils.intentions_versions import KIND

intentions_bp = Blueprint("intentions_bp", __name__)

NOT_ENDORSED = ("Only an intention that is yours can be published. Press "
                "“This is mine” first.")


def _not_found():
    return jsonify({"error": "Not found"}), 404


@intentions_bp.before_request
def _gate():
    if not jobs.introductions_on():
        return _not_found()
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401
    if not jobs.introductions_available(current_user):
        return _not_found()
    return None


def _state(**more):
    from backend.routes.artifacts import _serialize
    version, state = page.overview(current_user)
    return jsonify({
        "artifact": (_serialize(version, version_number=UserArtifact
                                .version_count(current_user.id, KIND))
                     if version is not None else None),
        **state, **more})


def _changes(view):
    """A view that changes an entry: what the page showed is checked under
    the lock, and refused when it is not so any more."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except page.Changed:
            db.session.rollback()
            return content_changed_response()
    return wrapped


@intentions_bp.route("", methods=["GET"])
def get_intentions():
    return _state()


@intentions_bp.route("/entries/<key>/endorse", methods=["POST"])
@_changes
def endorse(key):
    page.endorse(current_user, key)
    return _state()


@intentions_bp.route("/entries/<key>/delete", methods=["POST"])
@_changes
def delete(key):
    row = page.delete(current_user, key)
    return _state(deleted={"id": row.id})


@intentions_bp.route("/deleted/<int:deleted_id>/restore", methods=["POST"])
@_changes
def restore(deleted_id):
    page.restore(current_user, deleted_id)
    return _state()


@intentions_bp.route("/entries/<key>/publish", methods=["POST"])
@_changes
def publish(key):
    if not publishing.switched_on():
        return _not_found()
    why = publishing.refusal(current_user)
    if why is not None:
        return jsonify({"error": why[1], "code": why[0]}), 403
    data = request.get_json(silent=True)
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "The text is empty.",
                        "code": "invalid"}), 400
    text = text.replace("\r\n", "\n").strip()
    if len(text) > publishing.MAX_TEXT_CHARS:
        return jsonify({
            "error": f"The text is longer than "
                     f"{publishing.MAX_TEXT_CHARS:,} characters.",
            "code": "invalid"}), 400
    try:
        refused = page.publish(current_user, key, text)
    except page.NotEndorsed:
        return jsonify({"error": NOT_ENDORSED, "code": "not_endorsed"}), 409
    return refused if refused is not None else _state()


@intentions_bp.route("/entries/<key>/keep", methods=["POST"])
@_changes
def keep(key):
    # Never publishes: with a text that is not public now, 409.
    data = request.get_json(silent=True)
    page.keep(current_user, key,
              data.get("text") if isinstance(data, dict) else None)
    return _state()


@intentions_bp.route("/published/<int:share_id>", methods=["DELETE"])
def take_back(share_id):
    # Also with public pages or public sharing off: what is not to be read
    # any more can always be taken back.
    if not page.take_back(current_user, share_id):
        return content_changed_response()
    return _state()
