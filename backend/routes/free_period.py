"""The free period that starts per person (#849; utils/free_period.py).

* GET  /api/free-period        → {free_period, reflection}
* POST /api/free-period/start  → {free_period, started}

The session only (no API token reaches them), JSON. Both answer 404 while
no source of a free period is on (COHORT_V1 off), as the experiment's
routes do. Ids, states, times and counts; nothing anyone wrote.
"""
from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from backend.utils import free_period as fp

free_period_bp = Blueprint("free_period_bp", __name__)

NONE_MESSAGE = "This account has no free period to start."
USED_MESSAGE = ("This account has had its free days already, so there is "
                "no free period to start.")


@free_period_bp.before_request
def _gate():
    from backend.utils.cohort import cohort_enabled
    if not cohort_enabled():
        return jsonify({"error": "Not found"}), 404
    return None


def _reflection_json(user):
    """Where "Not now" takes the person and how much of the first
    reflection's limit is left: its thread's paths (Text, Voice) once it
    was opened from the letter, the letter's path, and the usage while
    the period has not started."""
    from backend.utils import cohort as ch
    inv = ch.invitation_for_user(user.id)
    if not ch.is_live(inv) or inv.user_id != user.id:
        return None
    out = {"letter_path": f"/invitation/{inv.code}", "open": None,
           "started": bool(inv.reflection_started_at), "usage": None}
    if inv.reflection_started_at:
        from backend.routes.cohort import _open_paths
        from backend.models import Node
        from backend.extensions import db
        root = ch.reflection_root(inv, user.id)
        if root is not None:
            tip_id, _ = ch.thread_path(root.id, user.id)
            tip = db.session.get(Node, tip_id) if tip_id else None
            out["open"] = _open_paths(tip, root)
            out["root_id"] = root.id
    if fp.before_start(user):
        refl = fp.first_reflection(user)
        usage = fp.reflection_usage(user, refl) if refl else None
        if usage is not None:
            fp.note_limit_reached(user, refl, usage)
            out["usage"] = usage.as_json()
    from backend.extensions import db
    db.session.commit()
    return out


@free_period_bp.route("", methods=["GET"])
@login_required
def get_free_period():
    user = current_user._get_current_object()
    return jsonify({"free_period": fp.payload(user),
                    "reflection": _reflection_json(user)}), 200


@free_period_bp.route("/start", methods=["POST"])
@login_required
def start_free_period():
    """The dialog's "Start the N days". Once: a second press answers the
    period as it is (``started`` false). 409 ``free_period_none`` for an
    account the period does not apply to (no period offered, its
    invitation closed or declined, access of its own, payments off), 409
    ``free_period_used`` for one that had its free run another way (one
    per account: a subscription's trial, an alpha tester's month, a
    payment), 409 ``free_period_ended`` once it has ended. A JSON body, so
    another site
    can't make a signed-in browser send it."""
    if not request.is_json:
        return jsonify({"error": "JSON body required"}), 400
    user = current_user._get_current_object()
    if fp.used_elsewhere(user):
        # One free run per account (fp.free_run_used).
        return jsonify({"error": USED_MESSAGE,
                        "code": "free_period_used"}), 409
    if not fp.applies(user):
        return jsonify({"error": NONE_MESSAGE,
                        "code": "free_period_none"}), 409
    state = fp.state(user)
    if state == "ended":
        return jsonify({"error": "Your free period has ended.",
                        "code": "free_period_ended",
                        "free_period": fp.payload(user)}), 409
    started = False
    if state == "not_started":
        started = fp.start(user)
    return jsonify({"free_period": fp.payload(user),
                    "started": started}), 200
