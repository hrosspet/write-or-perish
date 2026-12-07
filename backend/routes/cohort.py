"""First letters' routes (experiment, dark behind COHORT_V1: every route
here answers 404 while it is off). The API, field by field, is in
docs/experiments/FIRST-LETTERS.md.

* invitation_bp (/api/invitation): the page at the link, no sign-in.
* cohort_bp (/api/cohort): the invited person, signed in: their letter,
  accepting it, the private reflection.
* cohort_admin_bp (/api/admin/cohorts): the founder's routes. They answer
  states, timestamps and the founder's own letters: never a node's text,
  never the id of the reflection.
* letter_assets_bp (/api/letter-assets): the letter page's preview cards
  and their pictures, read from the server's LETTER_ASSETS_DIR.

Nobody but the author gets a path to the reflection.
"""
from datetime import date, datetime

from flask import Blueprint, current_app, jsonify, request, send_file
from flask_login import current_user

from backend.extensions import db
from backend.models import Cohort, CohortInvitation, Node, User
from backend.utils import cohort as ch
from backend.utils.timefmt import iso_utc

invitation_bp = Blueprint("cohort_invitation_bp", __name__)
cohort_bp = Blueprint("cohort_bp", __name__)
cohort_admin_bp = Blueprint("cohort_admin_bp", __name__)
letter_assets_bp = Blueprint("letter_assets_bp", __name__)

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# Each part of a letter (opening, the part for the person, the private
# part) and the cohort's template.
MAX_LETTER_CHARS = 20_000
MAX_ABOUT_CHARS = 20_000
# The question the private reflection opens with.
MAX_FIRST_QUESTION_CHARS = 2_000
# The cohort's name (the NavBar link and Admin's list show it).
MAX_NAME_CHARS = 60
MAX_FOUNDER_NAME_CHARS = 64
# How long a browser keeps a preview picture before it asks again.
PICTURE_MAX_AGE_SECONDS = 3600

LETTER_EMPTY = "The letter is empty. Write at least one of its parts."


def _not_found():
    return jsonify({"error": ch.NOT_FOUND}), 404


@invitation_bp.before_request
@letter_assets_bp.before_request
def _public_gate():
    if not ch.cohort_enabled():
        return _not_found()
    return None


@cohort_bp.before_request
def _user_gate():
    if not ch.cohort_enabled():
        return _not_found()
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401
    return None


@cohort_admin_bp.before_request
def _admin_gate():
    if not ch.cohort_enabled():
        return _not_found()
    if not current_user.is_authenticated:
        return jsonify({"error": "Authentication required"}), 401
    if not getattr(current_user, "is_admin", False):
        return jsonify({"error": "Forbidden"}), 403
    return None


def _now():
    return datetime.utcnow()


def _no_store(response):
    """The invitation's answers carry a letter about a person: never
    cached, never indexed."""
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _letter_event(inv, kind, detail=None):
    """The reading record (utils/letter_tracking.record): after the
    route's own commit; never raises, never in the way."""
    from backend.utils.letter_tracking import record
    record(inv, kind, detail)


def _error_answers(view):
    """A view that raises CohortError answers with it."""
    from functools import wraps

    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except ch.CohortError as e:
            db.session.rollback()
            return e.response()
    return wrapped


# ── Serializers ─────────────────────────────────────────────────────────

def _open_paths(tip):
    """Where the existing pages open the reflection thread at *tip*: the
    thread page (Text) and Voice mode."""
    if tip is None:
        return None
    pending = tip.node_type == "llm" and tip.llm_task_status in (
        "pending", "processing")
    if pending:
        return {"text": f"/node/{tip.id}?awaitLlm={tip.id}",
                "voice": f"/voice?resume={tip.id}"}
    return {"text": f"/node/{tip.id}", "voice": f"/voice?parent={tip.id}"}


# An AI reply that will not come: the page offers to ask for it again.
_REPLY_FAILED = ("failed", "cancelled")


def _failed_reply(tip):
    return (tip is not None and tip.node_type == "llm"
            and tip.llm_task_status in _REPLY_FAILED)


def _reply_failure_reason(tip):
    """Why *tip* (a failed reply) did not come, when its stored text says
    something of its own (a spend limit, the provider not answering); None
    for the generic "couldn't write this reply", which the letter page's
    own sentence already says."""
    from backend.utils.error_privacy import (
        REPLY_FAILED_TEXT, REPLY_NOT_STARTED_TEXT)
    text = (tip.llm_task_error or "").strip()
    if not text or text in (REPLY_FAILED_TEXT, REPLY_NOT_STARTED_TEXT):
        return None
    return text


def _reflection_json(inv, user_id):
    """The private reflection's thread: its root, its tip and where to
    open it."""
    root = ch.reflection_root(inv, user_id)
    started_at = inv.reflection_started_at
    if root is None:
        return {"node_id": None, "started_at": iso_utc(started_at),
                "tip_node_id": None, "tip_is_ai": None, "tip_status": None,
                "tip_error": None, "tip_is_opening": None, "open": None}
    tip_id, _path = ch.thread_path(root.id, user_id)
    tip = db.session.get(Node, tip_id) if tip_id else None
    failed = _failed_reply(tip)
    return {
        "node_id": root.id,
        "started_at": iso_utc(started_at),
        "tip_node_id": tip.id if tip else None,
        "tip_is_ai": (tip.node_type == "llm") if tip else None,
        "tip_status": tip.llm_task_status if tip else None,
        # Why the last reply (the opening, or a later one) did not come:
        # the text written for its owner, when it is more than the
        # generic failure.
        "tip_error": _reply_failure_reason(tip) if failed else None,
        "tip_is_opening": (tip.parent_id == root.id) if tip else None,
        "open": _open_paths(tip),
    }


def _me_json(inv):
    uid = current_user.id
    cohort = db.session.get(Cohort, inv.cohort_id)
    return {
        "id": inv.id,
        # The person's own link: their letter page.
        "code": inv.code,
        "state": ch.invitation_state(inv),
        "cohort": {
            "name": cohort.name,
            "slug": cohort.slug,
            "founder": ch.founder_name(cohort),
            "free_until": (cohort.free_until.isoformat()
                           if cohort.free_until else None),
        },
        "opening": ch.opening_of(inv, cohort),
        "letter": inv.get_letter(),
        # The private part, for the account that accepted the invitation
        # only (this route answers the caller's own invitation).
        "letter_private": inv.get_letter_private() or None,
        # Whether a question was prepared for the private reflection; the
        # question itself is only in the reflection's prompt.
        "has_question": bool(inv.first_question),
        "claimed_at": iso_utc(inv.claimed_at),
        "declined_at": iso_utc(inv.declined_at),
        "closed_at": iso_utc(inv.closed_at),
        "reflection": _reflection_json(inv, uid),
    }


def _my_live_invitation():
    """The caller's live invitation, or raises CohortError."""
    inv = ch.invitation_for_user(current_user.id)
    if inv is None:
        raise ch.CohortError(ch.NO_INVITATION, 404, code="cohort_none")
    if not ch.is_live(inv):
        raise ch.CohortError(ch.NOT_OPEN, 409, code="cohort_not_open")
    return inv


# ── The page at the link (no sign-in) ───────────────────────────────────

@invitation_bp.route("/<code>", methods=["GET"])
def get_invitation(code):
    """The letter page. The first opening is kept as a time, and each one
    in the reading record (utils/letter_tracking: when, the invitation's
    state, and whether the reader was signed out, the invited account or
    another; nothing else about the visitor). Once accepted the letter is
    no longer served here (the person reads it through /api/cohort/me)."""
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _no_store(_not_found()[0]), 404
    if inv.first_opened_at is None:
        inv.first_opened_at = _now()
        db.session.commit()
    cohort = db.session.get(Cohort, inv.cohort_id)
    state = ch.public_state(inv)
    # The reading record: one visit (not the founder's own).
    _letter_event(inv, "opened", {"state": state})
    body = {
        "cohort": {"name": cohort.name},
        "founder": ch.founder_name(cohort),
        "state": state,
        "viewer": _viewer_json(inv),
    }
    if state == "open":
        # The opening and the part written for the person: anyone with
        # the link reads them.
        body["opening"] = ch.opening_of(inv, cohort)
        body["letter"] = inv.get_letter()
        # Whom it is for, so that anyone else at the link is told and
        # offered the waiting list (Peter, 2026-11-30). Null for an
        # invitation made without a handle.
        body["for"] = inv.x_handle
        # The letter has a private part, for the invited account once it
        # accepted the invitation. Only that it exists: never its text or
        # its length (the page shows the same placeholder for every
        # invitation). The text comes from GET /api/cohort/me.
        body["has_private"] = bool(inv.letter_private)
    return _no_store(jsonify(body)), 200


def _viewer_json(inv):
    """Who is looking, for the page's buttons: null when nobody is signed
    in; else whether the invitation is theirs, whether they sent it,
    whether the account is let in, and whether it is on the waiting list
    for having come through an invitation's link. Reads only: the GET
    that answers it changes nothing about the viewer (a page elsewhere
    could make a browser fetch it)."""
    if not current_user.is_authenticated:
        return None
    from backend.utils.approval import counts_as_approved
    user = current_user._get_current_object()
    return {
        "invited": ch.invitation_is_for(inv, user),
        "founder": ch.is_founder_of(inv, user),
        "let_in": counts_as_approved(user),
        "on_waitlist": bool(user.came_through_invitation_id)
        and not counts_as_approved(user),
    }


@invitation_bp.route("/<code>/decline", methods=["POST"])
def decline_invitation(code):
    """"Not for me". Asks nothing. Only the invited account, signed in:
    before the invitation is accepted, the X account it was made for;
    afterwards, the account that accepted it. Signed out, nobody can
    decline it (Peter, 2026-12-04: anyone holding the link could have
    declined someone else's invitation); the page offers Not for me only
    after the sign-in."""
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _no_store(_not_found()[0]), 404
    if not current_user.is_authenticated:
        return _no_store(jsonify({"error": ch.DECLINE_SIGN_IN,
                                  "code": "cohort_sign_in_first"})), 401
    if inv.declined_at is not None:
        return _no_store(jsonify({"state": "declined"})), 200
    if inv.closed_at is not None:
        return _no_store(jsonify({"error": ch.NOT_OPEN,
                                  "code": "cohort_not_open"})), 409
    if ch.is_claimed(inv) and current_user.id != inv.user_id:
        return _no_store(jsonify({"error": ch.DECLINE_NOT_YOURS,
                                  "code": "cohort_not_yours"})), 403
    # A signed-in account that is not the invited one does not decline
    # someone else's invitation (Peter, 2026-11-30: "Not for me" is the
    # invited person's).
    if not ch.invitation_is_for(inv, current_user):
        return _no_store(jsonify({"error": ch.DECLINE_NOT_FOR_YOU,
                                  "code": "cohort_not_yours"})), 403
    inv.declined_at = _now()
    db.session.commit()
    _letter_event(inv, "declined")
    return _no_store(jsonify({"state": "declined"})), 200


@invitation_bp.route("/<code>/waitlist", methods=["POST"])
def join_waitlist(code):
    """The page at the link sends this when it loads for a signed-in
    account that is not the invited one (Peter, 2026-11-30: that account
    exists already, so it is on the waiting list at once, with nothing to
    press): utils/cohort.came_through, once per account, for a live
    invitation only. A POST with a JSON body, so that another site can't
    make a signed-in browser send it (the session cookie is SameSite=Lax,
    and a cross-site JSON request needs the browser's permission first).
    Answers the viewer as the GET does. Reachable for an account waiting
    for approval (the invitation's routes are)."""
    if not request.is_json:
        return _no_store(jsonify({"error": "JSON body required"})), 400
    if not current_user.is_authenticated:
        return _no_store(jsonify({"error": "Authentication required"})), 401
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _no_store(_not_found()[0]), 404
    ch.came_through(current_user._get_current_object(), inv)
    return _no_store(jsonify({"viewer": _viewer_json(inv)})), 200


# ── The letter page's preview cards ─────────────────────────────────────

@letter_assets_bp.route("/previews", methods=["GET"])
def letter_previews():
    """The cards for links and notes in letters: {"links", "notes"}, read
    from the server's previews.json (utils/letter_assets). Empty when
    there is none; the page then shows no cards."""
    from backend.utils.letter_assets import preview_table
    response = jsonify(preview_table(current_app.config))
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "no-cache"
    return response, 200


@letter_assets_bp.route("/pictures/<name>", methods=["GET"])
def letter_picture(name):
    """A picture a card names, from LETTER_ASSETS_DIR: one plain file
    name with an allowed extension, inside the directory; anything else
    is 404."""
    from backend.utils.letter_assets import picture_path
    path = picture_path(current_app.config, name)
    if path is None:
        return _not_found()
    response = send_file(path, max_age=PICTURE_MAX_AGE_SECONDS,
                         conditional=True)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


# ── The invited person ──────────────────────────────────────────────────

@cohort_bp.route("/me", methods=["GET"])
def me():
    inv = ch.invitation_for_user(current_user.id)
    owned = ch.owned_cohorts(current_user.id)
    return jsonify({
        "invitation": _me_json(inv) if inv is not None else None,
        "owner_of": [{"id": c.id, "name": c.name, "slug": c.slug}
                     for c in owned],
    }), 200


@cohort_bp.route("/claim", methods=["POST"])
@_error_answers
def claim():
    """Bind the invitation to the signed-in account. Idempotent for the
    account it is bound to."""
    data = request.get_json(silent=True) or {}
    inv = ch.invitation_by_code(data.get("code"))
    if inv is None:
        return _not_found()
    refused = ch.claim_refusal(inv, current_user)
    if refused is not None:
        raise refused
    if inv.user_id is None:
        # A conditional update: of two claims at once, one binds it, and
        # an invitation accepted once is never accepted again.
        now = _now()
        bound = CohortInvitation.query.filter(
            CohortInvitation.id == inv.id,
            CohortInvitation.user_id.is_(None),
            CohortInvitation.claimed_at.is_(None)).update(
            {CohortInvitation.user_id: current_user.id,
             CohortInvitation.claimed_at: now,
             CohortInvitation.first_opened_at: (
                 inv.first_opened_at or now)},
            synchronize_session=False)
        db.session.commit()
        db.session.refresh(inv)
        if not bound and inv.user_id != current_user.id:
            raise ch.CohortError(ch.TAKEN, 409, code="cohort_taken")
        _reconcile_free_ceiling([current_user.id])
        if bound:
            _letter_event(inv, "accepted")
    return jsonify({"invitation": _me_json(inv)}), 200


def _reconcile_free_ceiling(user_ids):
    """The free period's ceiling starts or changes (an invitation
    accepted, the cohort's Free until edited): the stored trial block of
    each account follows at once (spend.reconcile_trial_cap), so a block
    left by an earlier ceiling, with nothing spent since acceptance, does
    not stop it. Commits."""
    from backend.utils.spend import reconcile_trial_cap
    ch.forget_cohort_cache()
    for user in User.query.filter(User.id.in_(list(user_ids))).all():
        reconcile_trial_cap(user, current_app.config)
    db.session.commit()


@cohort_bp.route("/reflection/start", methods=["POST"])
@_error_answers
def start_reflection():
    """Start the private reflection, or answer the one already started.
    The thread is the person's own private agentic thread under a prompt
    node with the key cohort_first_reflection
    (utils/cohort.compose_reflection_prompt), and the AI writes the first
    message on the person's own model: the question stored on the
    invitation word for word, or the default. A thread that ends in an AI
    reply that failed (its opening, or a later reply) gets that reply
    asked for again, under the same parent: the letter page's "Try
    again"."""
    from backend.utils.context_artifacts import attach_context_artifacts
    from backend.utils.llm_nodes import (
        AIUsageRefused, ReadOnlyModelRefused, TooManyReplies,
        ai_usage_refused_response, create_llm_placeholder,
        pick_model_for_generation, read_only_model_response)
    from backend.utils.placeholders import UserExportValidationError
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import SpendCapExceeded, spend_cap_response
    from backend.utils.subscriptions import (
        SubscriptionRequired, subscription_required_response)
    from backend.utils.thread_size import ThreadTooLong, reply_skipped_fields

    inv = _my_live_invitation()
    user = current_user
    data = request.get_json(silent=True) or {}
    mode = data.get("mode") or "text"
    if mode not in ("text", "voice"):
        return jsonify({"error": "mode must be text or voice"}), 400
    if not account_allows_ai(user):
        return jsonify({"error": ch.AI_OFF_REFLECTION,
                        "code": "ai_usage_none"}), 403
    if mode == "voice" and not user.has_voice_mode:
        return jsonify({"error": "Voice mode is not available on this "
                                 "account. Choose text.",
                        "code": "voice_unavailable"}), 403

    root = ch.reflection_root(inv, user.id)
    # The reply to ask for again: when the thread ends in an AI reply that
    # failed (the opening, or a later one), a new one is written under the
    # same parent, as the thread page's Try again does.
    retry_parent = None
    tip = None
    if root is not None:
        tip_id, _ = ch.thread_path(root.id, user.id)
        tip = db.session.get(Node, tip_id) if tip_id else None
        if _failed_reply(tip):
            retry_parent = (db.session.get(Node, tip.parent_id)
                            if tip.parent_id else None)
            if retry_parent is None or retry_parent.deleted_at is not None:
                retry_parent = root
    if root is not None and retry_parent is None:
        alive = Node.query.filter(Node.parent_id == root.id,
                                  Node.deleted_at.is_(None)).all()
        if any(not (n.node_type == "llm" and n.llm_task_status == "failed")
               for n in alive):
            _letter_event(inv, "reflection_start",
                          {"mode": mode, "how": "going"})
            return jsonify({
                "created": False,
                "reflection_node_id": root.id,
                "opening_node_id": None,
                "task_id": None,
                "mode": mode,
                "open": _open_paths(tip),
            }), 200

    cohort = db.session.get(Cohort, inv.cohort_id)
    ai_usage = user.default_ai_usage
    created = root is None
    if created:
        text = ch.compose_reflection_prompt(user.id, cohort, inv, mode)
        version = ch.reflection_prompt_version(user.id, text)
        root = Node(user_id=user.id, human_owner_id=user.id, parent_id=None,
                    node_type="user", privacy_level="private",
                    ai_usage=ai_usage)
        db.session.add(root)
        db.session.flush()
        attach_context_artifacts(root.id, user.id, prompt_record=version)
        inv.reflection_node_id = root.id
        if inv.reflection_started_at is None:
            inv.reflection_started_at = _now()
    model_id = pick_model_for_generation(None if created else root, user)
    body = {"created": created, "reflection_node_id": root.id, "mode": mode}
    # The reading record: which card started it, and how.
    started = {"mode": mode, "how": "new" if created else "retry"}
    try:
        llm_node, task_id = create_llm_placeholder(
            (retry_parent or root).id, model_id, user.id, ai_usage=ai_usage,
            source_mode="voice" if mode == "voice" else "textmode")
    except SubscriptionRequired:
        db.session.rollback()
        return subscription_required_response(user)
    except SpendCapExceeded:
        db.session.rollback()
        return spend_cap_response(user)
    except AIUsageRefused as e:
        db.session.rollback()
        return ai_usage_refused_response(e)
    except ReadOnlyModelRefused as e:
        db.session.rollback()
        return read_only_model_response(e)
    except UserExportValidationError as e:
        # The person's own prompt asks for an export it may not have: the
        # thread is kept, the opening skipped, as Text mode does.
        db.session.commit()
        _letter_event(inv, "reflection_start", started)
        body.update(opening_node_id=None, task_id=None, llm_error=str(e),
                    open=None)
        return jsonify(body), 202
    except (ThreadTooLong, TooManyReplies) as e:
        db.session.commit()
        _letter_event(inv, "reflection_start", started)
        body.update(opening_node_id=None, task_id=None, open=None,
                    **reply_skipped_fields(e))
        return jsonify(body), 202
    db.session.commit()
    _letter_event(inv, "reflection_start", started)
    body.update(opening_node_id=llm_node.id, task_id=task_id,
                open=_open_paths(llm_node))
    return jsonify(body), 202


@cohort_bp.route("/profile-seen", methods=["POST"])
@_error_answers
def profile_seen():
    """The banner about the prepared profile is done with: the person
    opened their profile page or dismissed it. Once, for good."""
    inv = ch.invitation_for_user(current_user.id)
    if inv is None:
        raise ch.CohortError(ch.NO_INVITATION, 404, code="cohort_none")
    if inv.profile_banner_done_at is None:
        inv.profile_banner_done_at = _now()
        db.session.commit()
    return jsonify(ch.profile_banner_fields(inv, current_user)), 200


# ── The founder (admin routes) ──────────────────────────────────────────

def _owned_cohort_or_404(cohort_id):
    cohort = db.session.get(Cohort, cohort_id)
    if cohort is None or cohort.owner_user_id != current_user.id:
        raise ch.CohortError(ch.NOT_FOUND, 404)
    return cohort


def _admin_cohort_json(cohort):
    counts = {}
    for inv in CohortInvitation.query.filter_by(cohort_id=cohort.id):
        state = ch.invitation_state(inv)
        counts[state] = counts.get(state, 0) + 1
    return {
        "id": cohort.id,
        "slug": cohort.slug,
        "name": cohort.name,
        # The letter template: the opening of every new invitation.
        "about": cohort.about,
        "founder_name": cohort.founder_name,
        "founder": ch.founder_name(cohort),
        "free_until": (cohort.free_until.isoformat()
                       if cohort.free_until else None),
        "created_at": iso_utc(cohort.created_at),
        "state_counts": counts,
    }


_TIMESTAMPS = ("created_at", "first_opened_at", "claimed_at",
               "reflection_started_at", "declined_at", "closed_at")


def _admin_invitation_json(inv, cohort=None):
    """States, timestamps and the founder's own letter in its four parts
    (he wrote them; these routes are his alone). No node id, no node
    text, nothing the person wrote."""
    user = db.session.get(User, inv.user_id) if inv.user_id else None
    out = {
        "id": inv.id,
        "x_handle": inv.x_handle,
        "username": user.username if user else None,
        "account_deleted": bool(user and user.deleted_at),
        "state": ch.invitation_state(inv),
        "link": f"/invitation/{inv.code}",
        "opening": ch.opening_of(inv, cohort),
        "letter": inv.get_letter(),
        "letter_private": inv.get_letter_private() or None,
        "first_question": inv.get_first_question() or None,
    }
    for name in _TIMESTAMPS:
        out[name] = iso_utc(getattr(inv, name))
    return out


class _BadField(Exception):
    pass


def _text(data, key, limit, required=False):
    value = data.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise _BadField(f"{key} is required.")
        return None
    if not isinstance(value, str):
        raise _BadField(f"{key} must be text.")
    value = value.strip()
    if len(value) > limit:
        raise _BadField(f"{key} can have up to {limit:,} characters.")
    return value


def _day(data, key):
    value = data.get(key)
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise _BadField(f"{key} must be a date (YYYY-MM-DD).")


_COHORT_FIELDS = ("name", "about", "founder_name", "free_until")


def _apply_cohort_fields(cohort, data, creating=False):
    """Set the fields *data* carries (all of them when creating). Raises
    _BadField."""
    for key in _COHORT_FIELDS:
        if not creating and key not in data:
            continue
        if key == "name":
            cohort.name = " ".join((_text(data, "name", MAX_NAME_CHARS,
                                          required=True) or "").split())
        elif key == "about":
            cohort.about = _text(data, key, MAX_ABOUT_CHARS)
        elif key == "founder_name":
            cohort.founder_name = _text(data, key, MAX_FOUNDER_NAME_CHARS)
        elif key == "free_until":
            cohort.free_until = _day(data, key)


@cohort_admin_bp.route("", methods=["GET"])
def admin_list_cohorts():
    return jsonify({"cohorts": [_admin_cohort_json(c) for c in
                                ch.owned_cohorts(current_user.id)],
                    # The free period's length by default: the trial's
                    # (Peter, 2026-11-30); the form fills Free until with it.
                    "free_days": int(current_app.config.get(
                        "SUBSCRIPTION_TRIAL_DAYS", 14) or 0)}), 200


@cohort_admin_bp.route("", methods=["POST"])
def admin_create_cohort():
    data = request.get_json(silent=True) or {}
    cohort = Cohort(owner_user_id=current_user.id)
    try:
        _apply_cohort_fields(cohort, data, creating=True)
        slug = _text(data, "slug", 64)
    except _BadField as e:
        return jsonify({"error": str(e)}), 400
    if slug is not None:
        import re
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", slug):
            return jsonify({"error": "slug can hold a-z, 0-9 and -."}), 400
        if Cohort.query.filter_by(slug=slug).first() is not None:
            return jsonify({"error": "That slug is taken."}), 409
    cohort.slug = slug or ch.slugify(cohort.name)
    db.session.add(cohort)
    db.session.commit()
    return jsonify({"cohort": _admin_cohort_json(cohort)}), 201


@cohort_admin_bp.route("/<int:cohort_id>", methods=["GET"])
@_error_answers
def admin_get_cohort(cohort_id):
    cohort = _owned_cohort_or_404(cohort_id)
    return jsonify({"cohort": _admin_cohort_json(cohort)}), 200


@cohort_admin_bp.route("/<int:cohort_id>", methods=["PUT"])
@_error_answers
def admin_update_cohort(cohort_id):
    """Only the fields present change. A changed template changes no
    invitation made already: each keeps its own opening."""
    cohort = _owned_cohort_or_404(cohort_id)
    data = request.get_json(silent=True) or {}
    old_free_until = cohort.free_until
    try:
        _apply_cohort_fields(cohort, data)
    except _BadField as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    db.session.commit()
    if cohort.free_until != old_free_until:
        # The free period's ceiling follows its dates at once.
        _reconcile_free_ceiling([uid for (uid,) in db.session.query(
            CohortInvitation.user_id).filter(
            CohortInvitation.cohort_id == cohort.id,
            CohortInvitation.user_id.isnot(None),
            CohortInvitation.declined_at.is_(None),
            CohortInvitation.closed_at.is_(None))])
    return jsonify({"cohort": _admin_cohort_json(cohort)}), 200


@cohort_admin_bp.route("/<int:cohort_id>/invitations", methods=["GET"])
@_error_answers
def admin_list_invitations(cohort_id):
    cohort = _owned_cohort_or_404(cohort_id)
    rows = (CohortInvitation.query.filter_by(cohort_id=cohort.id)
            .order_by(CohortInvitation.created_at.asc(),
                      CohortInvitation.id.asc()).all())
    came = [dict(r, came_at=iso_utc(r["came_at"]))
            for r in ch.came_through_rows(cohort)]
    return jsonify({"invitations": [_admin_invitation_json(i, cohort)
                                    for i in rows],
                    "came_through": came}), 200


def _letter_parts(data, partial=False):
    """The letter's parts in *data*: {field: text or None}, only the
    fields present when *partial*. Raises _BadField."""
    limits = {"opening": MAX_LETTER_CHARS, "letter": MAX_LETTER_CHARS,
              "letter_private": MAX_LETTER_CHARS,
              "first_question": MAX_FIRST_QUESTION_CHARS}
    return {key: _text(data, key, limit) for key, limit in limits.items()
            if not partial or key in data}


_SETTERS = {"opening": "set_opening", "letter": "set_letter",
            "letter_private": "set_letter_private",
            "first_question": "set_first_question"}


def _letter_is_empty(inv, cohort):
    return not any(t.strip() for t in (
        ch.opening_of(inv, cohort), inv.get_letter(),
        inv.get_letter_private()))


@cohort_admin_bp.route("/<int:cohort_id>/invitations", methods=["POST"])
@_error_answers
def admin_create_invitation(cohort_id):
    """An invitation for an X handle, with the founder's letter. Without
    ``opening`` (or with an empty one) the opening is the cohort's
    template with ``[handle]`` replaced by the handle as he typed it. The
    handle is approved through the admin whitelist's own function, so the
    person's X sign-in finds or creates an approved account. Loore sends
    nothing: the founder sends the link himself. Without ``x_handle`` any
    signed-in account holding the link may accept it (for trying it
    locally)."""
    cohort = _owned_cohort_or_404(cohort_id)
    data = request.get_json(silent=True) or {}
    try:
        parts = _letter_parts(data)
    except _BadField as e:
        return jsonify({"error": str(e)}), 400
    raw_handle = (data.get("x_handle")
                  if isinstance(data.get("x_handle"), str) else "")
    written = ch.handle_as_written(raw_handle)
    handle = ch.clean_handle(raw_handle)
    if not handle and not current_app.config.get(
            "COHORT_ALLOW_OPEN_INVITATIONS", False):
        # Without a handle, whoever opens the link first would accept it.
        return jsonify({"error": "An invitation needs the person's X "
                                 "handle.",
                        "code": "cohort_handle_required"}), 400
    inv = CohortInvitation(cohort_id=cohort.id, code=ch.new_code(),
                           x_handle=handle or None)
    if parts["opening"] is None:
        parts["opening"] = ch.opening_from_template(cohort.about, written)
    for key, value in parts.items():
        getattr(inv, _SETTERS[key])(value)
    if _letter_is_empty(inv, cohort):
        return jsonify({"error": LETTER_EMPTY}), 400
    if handle:
        if CohortInvitation.query.filter_by(
                cohort_id=cohort.id, x_handle=handle).first() is not None:
            return jsonify({"error": f"There is already an invitation for "
                                     f"@{handle} in this cohort."}), 409
        _user, inv.x_id = ch.prepare_invited_account(
            handle, x_lookup=data.get("x_lookup") is True,
            payer_id=current_user.id)
    db.session.add(inv)
    db.session.commit()
    body = _admin_invitation_json(inv, cohort)
    return jsonify({"invitation": body, "link": body["link"]}), 201


@cohort_admin_bp.route(
    "/<int:cohort_id>/came_through/<int:user_id>/activate", methods=["POST"])
@_error_answers
def admin_activate_came_through(cohort_id, user_id):
    """Activate an account listed under "Came through an invitation link"
    (an account that came through one of this cohort's links): an explicit
    approval by hand, refused for a blocked account (utils/cohort.
    activate_came_through). Any other account answers 404."""
    cohort = _owned_cohort_or_404(cohort_id)
    user = db.session.get(User, user_id)
    inv = (db.session.get(CohortInvitation, user.came_through_invitation_id)
           if user is not None and user.came_through_invitation_id else None)
    if inv is None or inv.cohort_id != cohort.id:
        raise ch.CohortError(ch.NOT_FOUND, 404)
    ch.activate_came_through(user)
    return jsonify({"status": ch.came_through_status(user)}), 200


def _owned_invitation_or_404(cohort_id, invitation_id):
    cohort = _owned_cohort_or_404(cohort_id)
    inv = db.session.get(CohortInvitation, invitation_id)
    if inv is None or inv.cohort_id != cohort.id:
        raise ch.CohortError(ch.NOT_FOUND, 404)
    return cohort, inv


@cohort_admin_bp.route("/<int:cohort_id>/invitations/<int:invitation_id>",
                       methods=["PUT"])
@_error_answers
def admin_update_invitation(cohort_id, invitation_id):
    """The founder edits his letter: any of ``opening``, ``letter``,
    ``letter_private``, ``first_question``; only the fields present
    change (an empty one is cleared; an empty opening falls back to the
    template). Only while nobody has accepted the invitation."""
    cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    if not ch.is_live(inv):
        return jsonify({"error": ch.NOT_OPEN, "code": "cohort_not_open"}), 409
    if ch.is_claimed(inv):
        return jsonify({"error": "The letter can't be changed after the "
                                 "invitation was accepted.",
                        "code": "cohort_claimed"}), 409
    data = request.get_json(silent=True) or {}
    try:
        parts = _letter_parts(data, partial=True)
    except _BadField as e:
        return jsonify({"error": str(e)}), 400
    for key, value in parts.items():
        getattr(inv, _SETTERS[key])(value)
    if _letter_is_empty(inv, cohort):
        db.session.rollback()
        return jsonify({"error": LETTER_EMPTY}), 400
    db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv, cohort)}), 200


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/reopen",
    methods=["POST"])
@_error_answers
def admin_reopen(cohort_id, invitation_id):
    """Undo a "Not for me" given before anyone accepted the invitation (a
    click by mistake): the link shows the letter again. An invitation
    accepted once, or closed by the founder, stays as it is. Loore tells
    nobody."""
    cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    if inv.declined_at is None or inv.closed_at is not None \
            or ch.is_claimed(inv):
        return jsonify({"error": "Only an invitation declined before anyone "
                                 "accepted it can be reopened.",
                        "code": "cohort_not_reopenable"}), 409
    inv.declined_at = None
    db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv, cohort)}), 200


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/close",
    methods=["POST"])
@_error_answers
def admin_close(cohort_id, invitation_id):
    """Close: the invitation ends. The link no longer shows the letter,
    and the free period of the account that accepted it ends. Loore tells
    nobody."""
    cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    if inv.closed_at is None and inv.declined_at is None:
        inv.closed_at = _now()
        db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv, cohort)}), 200
