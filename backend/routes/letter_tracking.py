"""First letters' reading record: its routes (experiment, dark behind
COHORT_V1; every route answers 404 while it is off). What is recorded
and why is in backend/utils/letter_tracking.py and in
docs/experiments/FIRST-LETTERS.md, "The reading record".

One blueprint, registered under /api:

* POST /api/invitation/<code>/events: the letter page's events. Public
  (no sign-in), so it answers 204 with an empty body to everything,
  whether the code exists or not and whether the events were kept or
  not: nothing in its answer helps to probe it.
* GET /api/cohort/reflection/tracking?node=<id> and POST
  /api/cohort/reflection/signals: the reflection's Voice and Text pages,
  signed in as the invited account.
* GET /api/admin/cohorts/<id>/letter-tracking and GET
  /api/admin/cohorts/<id>/invitations/<iid>/timeline: the founder's, his
  own cohorts only.
"""
from functools import wraps

from flask import Blueprint, jsonify, make_response, request
from flask_login import current_user

from backend.extensions import db
from backend.models import Cohort, CohortInvitation
from backend.utils import cohort as ch
from backend.utils import letter_tracking as lt

letter_tracking_bp = Blueprint("letter_tracking_bp", __name__)


def _not_found():
    return jsonify({"error": ch.NOT_FOUND}), 404


def _flag(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not ch.cohort_enabled():
            return _not_found()
        return view(*args, **kwargs)
    return wrapped


def _signed_in(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not ch.cohort_enabled():
            return _not_found()
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required"}), 401
        return view(*args, **kwargs)
    return wrapped


def _founder(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not ch.cohort_enabled():
            return _not_found()
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required"}), 401
        if not getattr(current_user, "is_admin", False):
            return jsonify({"error": "Forbidden"}), 403
        return view(*args, **kwargs)
    return wrapped


def _nothing():
    """204, no body, never cached."""
    response = make_response("", 204)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _body():
    """The request's body as text, or None when it is larger than the
    events' cap (read no further than the cap)."""
    length = request.content_length
    if length is not None and length > lt.MAX_BODY_BYTES:
        return None
    raw = request.stream.read(lt.MAX_BODY_BYTES + 1)
    if len(raw) > lt.MAX_BODY_BYTES:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


# ── The letter page (public) ────────────────────────────────────────────

@letter_tracking_bp.route("/invitation/<code>/events", methods=["POST"])
@_flag
def letter_events(code):
    """The letter page's events, as text (navigator.sendBeacon and fetch
    with keepalive send it so: a JSON body would need the browser's
    permission first). The reader is the session's: signed out, the
    invited account, or another one; the founder's are dropped. A
    request from another site carries no session (the cookie is
    SameSite=Lax), so it is recorded as signed out, never as the invited
    person."""
    raw = _body()
    if raw is not None:
        user = (current_user._get_current_object()
                if current_user.is_authenticated else None)
        lt.accept_browser_events(code, raw, user)
    return _nothing()


# ── The reflection's Voice and Text pages (the invited account) ─────────

def _node_param(value):
    try:
        node_id = int(value)
    except (TypeError, ValueError):
        return None
    return node_id if node_id > 0 else None


@letter_tracking_bp.route("/cohort/reflection/tracking", methods=["GET"])
@_signed_in
def reflection_tracking():
    """Whether the thread at ?node= is the caller's own private
    reflection, whose pages then send their signals. Ids only."""
    node_id = _node_param(request.args.get("node"))
    tracking = False
    if node_id is not None:
        try:
            tracking = lt.in_reflection(
                current_user._get_current_object(), node_id) is not None
        except Exception:  # noqa: BLE001 - no signals then
            db.session.rollback()
            tracking = False
    return jsonify({"tracking": tracking}), 200


@letter_tracking_bp.route("/cohort/reflection/signals", methods=["POST"])
@_signed_in
def reflection_signals():
    """One signal of the reflection's Voice or Text page: {node_id,
    kind}, kind one of utils/letter_tracking.REFLECTION_KINDS. 204 in
    every case."""
    data = request.get_json(silent=True) or {}
    if isinstance(data, dict):
        lt.accept_reflection_signal(current_user._get_current_object(),
                                    _node_param(data.get("node_id")),
                                    data.get("kind"))
    return _nothing()


# ── The founder ─────────────────────────────────────────────────────────

def _owned_cohort(cohort_id):
    cohort = db.session.get(Cohort, cohort_id)
    if cohort is None or cohort.owner_user_id != current_user.id:
        return None
    return cohort


@letter_tracking_bp.route("/admin/cohorts/<int:cohort_id>/letter-tracking",
                          methods=["GET"])
@_founder
def cohort_letter_tracking(cohort_id):
    """{"summaries": {invitation id: its line}} for the founder's
    cohort."""
    cohort = _owned_cohort(cohort_id)
    if cohort is None:
        return _not_found()
    summaries = lt.cohort_summaries(cohort)
    return jsonify({"summaries": {str(k): v for k, v in summaries.items()}}), 200


@letter_tracking_bp.route(
    "/admin/cohorts/<int:cohort_id>/invitations/<int:invitation_id>/timeline",
    methods=["GET"])
@_founder
def invitation_timeline(cohort_id, invitation_id):
    """The invitation's timeline (utils/letter_tracking.timeline): its
    line, visits, events, the reflection's turns and the days after it.
    States, times and counts: nothing anyone wrote."""
    cohort = _owned_cohort(cohort_id)
    inv = db.session.get(CohortInvitation, invitation_id) if cohort else None
    if inv is None or inv.cohort_id != cohort.id:
        return _not_found()
    return jsonify(lt.timeline(inv)), 200
