"""GET /api/public/status: what a page shown before sign-in needs to know
about this server (utils/public_status). Today only ``beta_wording``.

Open to everyone, signed out or in, approved or not, and the same answer
for all of them. Browsers may keep it for a minute; ``private`` keeps
shared caches from storing it, since a signed-in caller's answer can
carry the session's cookie.
"""
from flask import Blueprint, jsonify

from backend.utils.public_status import public_status

public_status_bp = Blueprint("public_status_bp", __name__)

CACHE_CONTROL = "private, max-age=60"


@public_status_bp.route("/status", methods=["GET"])
def get_public_status():
    response = jsonify(public_status())
    response.headers["Cache-Control"] = CACHE_CONTROL
    return response
