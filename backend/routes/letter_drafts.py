"""The letter screen's routes (first letters, COHORT_V1): under
/api/admin/cohorts/<cohort_id>/letter-drafts, the founder's own cohorts
only, admins only, 404 while COHORT_V1 is off. The work is in
utils/letter_drafts.py; the API is in docs/experiments/FIRST-LETTERS.md
("The letter screen").

Refusals are {"error": <a sentence>, "code": <code>}.
"""
from flask import Blueprint, jsonify, request
from flask_login import current_user

from backend.extensions import db
from backend.models import Cohort, LetterDraft
from backend.utils import cohort as ch
from backend.utils import letter_drafts as ld

letter_drafts_bp = Blueprint("letter_drafts_bp", __name__)


@letter_drafts_bp.before_request
def _gate():
    if not ch.cohort_enabled():
        return jsonify({"error": ch.NOT_FOUND}), 404
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401
    if not getattr(current_user, "is_admin", False):
        return jsonify({"error": "Forbidden"}), 403
    return None


def _answers(view):
    """A view that raises LetterError or CohortError answers with it."""
    from functools import wraps

    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except ld.LetterError as e:
            db.session.rollback()
            return jsonify({"error": e.message, "code": e.code}), e.status
        except ch.CohortError as e:
            db.session.rollback()
            return e.response()
    return wrapped


def _cohort(cohort_id):
    cohort = db.session.get(Cohort, cohort_id)
    if cohort is None or cohort.owner_user_id != current_user.id:
        raise ld.LetterError(ch.NOT_FOUND, 404, "not_found")
    return cohort


def _draft(cohort_id, draft_id):
    cohort = _cohort(cohort_id)
    draft = db.session.get(LetterDraft, draft_id)
    if draft is None or draft.cohort_id != cohort.id:
        raise ld.LetterError(ch.NOT_FOUND, 404, "not_found")
    return cohort, draft


def _answer(draft, status=200):
    # A page's request does not start the chain's next step; the beat
    # does (utils/letter_drafts.advance_chain).
    ld.refresh(draft, current_user.id, start_next=False)
    return jsonify({"draft": ld.draft_json(draft)}), status


@letter_drafts_bp.route("/<int:cohort_id>/letter-drafts", methods=["GET"])
@_answers
def list_drafts(cohort_id):
    cohort = _cohort(cohort_id)
    rows = (LetterDraft.query.filter_by(cohort_id=cohort.id)
            .order_by(LetterDraft.created_at.desc(), LetterDraft.id.desc())
            .all())
    return jsonify({"drafts": [ld.summary_json(d) for d in rows],
                    "model": ld.MODEL_ID,
                    "estimate_usd": ld.price_estimate_usd()}), 200


@letter_drafts_bp.route("/<int:cohort_id>/letter-drafts", methods=["POST"])
@_answers
def find_handle(cohort_id):
    """Step 1, Find: {x_handle}. The handle's draft (made now, or the one
    there is) with what the bucket and Loore hold for it."""
    cohort = _cohort(cohort_id)
    data = request.get_json(silent=True) or {}
    draft = ld.get_or_create(cohort, data.get("x_handle"))
    if not draft.invitation_id:
        ld.find(draft)
    return _answer(draft, 201)


@letter_drafts_bp.route("/<int:cohort_id>/letter-drafts/<int:draft_id>",
                        methods=["GET"])
@_answers
def get_draft(cohort_id, draft_id):
    _c, draft = _draft(cohort_id, draft_id)
    return _answer(draft)


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/find", methods=["POST"])
@_answers
def find_again(cohort_id, draft_id):
    _c, draft = _draft(cohort_id, draft_id)
    if draft.invitation_id:
        raise ld.LetterError(ld.SUBMITTED, 409, "letter_submitted")
    ld.find(draft)
    return _answer(draft)


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/steps/<step>",
    methods=["POST"])
@_answers
def start_step(cohort_id, draft_id, step):
    """Steps 2-6 one at a time: load, tweets, profile, intentions,
    generate."""
    _c, draft = _draft(cohort_id, draft_id)
    starter = ld.STARTERS.get(step)
    if starter is None:
        raise ld.LetterError("No such step.", 404, "not_found")
    if draft.chain and not draft.chain.get("done"):
        raise ld.LetterError(ld.BUSY, 409, "letter_busy")
    starter(draft, current_user.id)
    return _answer(draft, 202)


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/run", methods=["POST"])
@_answers
def run_steps(cohort_id, draft_id):
    """"Run steps 2-6": {intentions: bool (default true; false leaves
    step 5 out)}."""
    _c, draft = _draft(cohort_id, draft_id)
    data = request.get_json(silent=True) or {}
    ld.start_chain(draft, current_user.id,
                   intentions=data.get("intentions") is not False)
    return _answer(draft, 202)


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/stop", methods=["POST"])
@_answers
def stop_steps(cohort_id, draft_id):
    """Stops "Run steps 2-6" after the step under way (which runs to its
    end)."""
    _c, draft = _draft(cohort_id, draft_id)
    ld.stop_chain(draft)
    return _answer(draft)


@letter_drafts_bp.route("/<int:cohort_id>/letter-drafts/<int:draft_id>",
                        methods=["PUT"])
@_answers
def save(cohort_id, draft_id):
    """The founder's edits: {parts: {opening, public, covered, closing},
    questions: [three texts], chosen: index or null}."""
    _c, draft = _draft(cohort_id, draft_id)
    ld.save_edits(draft, request.get_json(silent=True) or {})
    return _answer(draft)


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/edits", methods=["DELETE"])
@_answers
def drop_edits(cohort_id, draft_id):
    """Drops the founder's edits for the newest draft the model wrote."""
    _c, draft = _draft(cohort_id, draft_id)
    ld.drop_edits(draft)
    return _answer(draft)


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/submit", methods=["POST"])
@_answers
def submit(cohort_id, draft_id):
    """Step 8: the invitation, made by the manual form's own code
    (routes/cohort.create_invitation) from the draft as it stands. Loore
    sends nothing; the answer carries the link."""
    from backend.routes.cohort import create_invitation
    cohort, draft = _draft(cohort_id, draft_id)
    if draft.invitation_id:
        raise ld.LetterError(ld.SUBMITTED, 409, "letter_submitted")
    if draft.state == "generating":
        # Its batch is collected into this draft first (its cost logged,
        # the batch deleted); Submit waits for it.
        raise ld.LetterError(ld.GENERATING, 409, "letter_busy")
    if ld.state_of(draft, "intentions") == "running":
        # The run ends first (its lists collected, its cost logged, its
        # batches deleted); Submit waits for it. Should one still run
        # after Submit, the beat moves it on all the same.
        raise ld.LetterError(ld.INFERRING, 409, "letter_busy")
    if not draft.get_raw_output():
        raise ld.LetterError(ld.NO_OUTPUT, 409, "letter_no_draft")
    body = ld.invitation_body(draft)
    response, status = create_invitation(cohort, body,
                                         payer_id=current_user.id)
    if status != 201:
        return response, status
    draft.invitation_id = response.get_json()["invitation"]["id"]
    draft.updated_at = ld._now()
    db.session.commit()
    return _answer(draft, 201)


@letter_drafts_bp.route("/<int:cohort_id>/letter-drafts/<int:draft_id>",
                        methods=["DELETE"])
@_answers
def delete(cohort_id, draft_id):
    """Deletes the draft (an invitation made from it stays). A batch
    still out for it is cancelled and registered for deletion first."""
    _c, draft = _draft(cohort_id, draft_id)
    ld.withdraw_batch(draft)
    db.session.delete(draft)
    db.session.commit()
    return jsonify({"deleted": True}), 200


# ── The draft's preview cards (the founder's preview) ──────────────────
#
# A letter's cards are served per letter at its link
# (routes/letter_cards.py), and a draft has no invitation, so no code,
# yet. These two routes give the founder the cards of his draft's text
# as saved, under the same gate as every route here: COHORT_V1, an
# admin, the owner of the draft's cohort. Nobody else reaches them, and
# they serve only the cards whose links and notes occur in that draft.

# As routes/letter_cards.PICTURE_MAX_AGE_SECONDS.
PICTURE_MAX_AGE_SECONDS = 3600


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/previews",
    methods=["GET"])
@_answers
def draft_previews(cohort_id, draft_id):
    """{"links", "notes"}: the cards of the draft's links and notes,
    pictures as URLs under this draft."""
    _c, draft = _draft(cohort_id, draft_id)
    base = (f"/api/admin/cohorts/{cohort_id}/letter-drafts/{draft.id}"
            f"/assets/")
    response = jsonify(ld.draft_cards(draft, lambda name: base + name))
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "private, no-store"
    return response, 200


@letter_drafts_bp.route(
    "/<int:cohort_id>/letter-drafts/<int:draft_id>/assets/<name>",
    methods=["GET"])
@_answers
def draft_picture(cohort_id, draft_id, name):
    """A picture one of the draft's cards names, from LETTER_ASSETS_DIR;
    anything else is 404."""
    from flask import current_app, send_file
    from backend.utils import letter_assets as la
    _c, draft = _draft(cohort_id, draft_id)
    if name not in la.picture_names(ld.draft_cards(draft)):
        raise ld.LetterError(ch.NOT_FOUND, 404, "not_found")
    path = la.picture_path(current_app.config, name)
    if path is None:
        raise ld.LetterError(ch.NOT_FOUND, 404, "not_found")
    response = send_file(path, max_age=PICTURE_MAX_AGE_SECONDS,
                         conditional=True)
    response.cache_control.public = False
    response.cache_control.private = True
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response
