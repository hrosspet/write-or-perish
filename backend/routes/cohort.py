"""The first cohort's routes (experiment, dark behind COHORT_V1: every
route here answers 404 while it is off). The API, field by field, is in
docs/experiments/FIRST-COHORT-API.md.

* invitation_bp (/api/invitation): the page at the link, no sign-in.
* cohort_bp (/api/cohort): the invited person's steps and the group page.
* cohort_admin_bp (/api/admin/cohorts): the founder's routes. They answer
  states, timestamps and the founder's own letters: never a node's text,
  never the id of an interview or of a report.

Nobody but the author gets a path to the interview or to a report that
was not sent. The report reaches the founder only through the Circles
audience the person sets with "Send" (routes/nodes.share_entry, the same
step as any share), and leaves him with the person's normal take-back.
"""
from datetime import date, datetime, timezone

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from backend.extensions import db
from backend.models import (
    Cohort, CohortInvitation, Node, NodeCircle, User,
)
from backend.utils import cohort as ch
from backend.utils.timefmt import iso_utc

invitation_bp = Blueprint("cohort_invitation_bp", __name__)
cohort_bp = Blueprint("cohort_bp", __name__)
cohort_admin_bp = Blueprint("cohort_admin_bp", __name__)

# ── Heuristics (named in docs/experiments/FIRST-COHORT-PR.md) ───────────
MAX_LETTER_CHARS = 20_000
MAX_ABOUT_CHARS = 20_000
# Round 3: what the group is (a sentence or two) and the question the
# private reflection opens with.
MAX_GROUP_ABOUT_CHARS = 2_000
MAX_FIRST_QUESTION_CHARS = 2_000
MAX_QUESTION_CHARS = 5_000
MAX_NAME_CHARS = 60          # a circle's name holds at most 60
MAX_FOUNDER_NAME_CHARS = 64
MAX_URL_CHARS = 512


def _not_found():
    return jsonify({"error": ch.NOT_FOUND}), 404


@invitation_bp.before_request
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
    """The invitation's answers carry a person's letter: never cached,
    never indexed."""
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "private, no-store"
    return response


# ── Shared serializers ──────────────────────────────────────────────────

def _own_alive(node_id, user_id):
    if not node_id:
        return None
    node = db.session.get(Node, node_id)
    return node if ch.own_node(node, user_id) else None


def _sent_node(inv, user_id):
    return ch.sent_report(inv, user_id)


def _shared_with_founder(inv, node):
    return ch.shared_with_founder(inv, node)


def _shared_with_group(inv, node):
    """*node* is shared with the group's circle."""
    from backend.utils.circles import is_shared_entry
    if node is None or not is_shared_entry(node):
        return False
    circle = ch.group_circle(db.session.get(Cohort, inv.cohort_id))
    return circle is not None and NodeCircle.query.filter_by(
        node_id=node.id, circle_id=circle.id).first() is not None


def _open_paths(tip):
    """Where the existing pages open the interview thread at *tip*: the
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
    for the generic "couldn't write this reply", which /cohort's own
    sentence already says."""
    from backend.utils.error_privacy import (
        REPLY_FAILED_TEXT, REPLY_NOT_STARTED_TEXT)
    text = (tip.llm_task_error or "").strip()
    if not text or text in (REPLY_FAILED_TEXT, REPLY_NOT_STARTED_TEXT):
        return None
    return text


def _interview_json(inv, user_id, kind="interview"):
    """The interview's (or, *kind* "reflection", the private
    reflection's) thread: its root, its tip and where to open it."""
    session = SESSIONS[kind]
    root = session["root"](inv, user_id)
    started_at = getattr(inv, session["started_at"])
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
        # the text written for its owner (llm_completion.reply_error_text),
        # when it is more than the generic failure.
        "tip_error": _reply_failure_reason(tip) if failed else None,
        "tip_is_opening": (tip.parent_id == root.id) if tip else None,
        "open": _open_paths(tip),
    }


def _report_json(inv, user_id):
    node = _own_alive(inv.report_node_id, user_id)
    sent = _sent_node(inv, user_id)
    return {
        # The person's draft: private, never shared (round 3).
        "node_id": node.id if node else None,
        # The report as the founder reads it (made by Send).
        "sent_node_id": sent.id if sent else None,
        "task_status": ch.task_status(inv, "report_task_status"),
        "drafted_at": iso_utc(inv.report_drafted_at),
        "sent_at": iso_utc(inv.report_sent_at),
        "skipped_at": iso_utc(inv.report_skipped_at),
        "shared_with_founder": _shared_with_founder(inv, sent),
        # A model wrote the draft now on the invitation.
        "written_by_loore": bool(node is not None
                                 and inv.report_written_by_model),
        # How many parts of the draft are blacked out now.
        "redactions": len(ch.stored_redactions(inv, node)),
        # Why there was nothing to draft: "no_ai" (the person's messages
        # are all set to No AI) or "empty" (they said nothing yet).
        "nothing_reason": (ch.nothing_reason(inv, user_id)
                           if inv.report_task_status == ch.NOTHING
                           else None),
    }


def _intro_json(inv, user_id):
    node = _own_alive(inv.intro_node_id, user_id)
    return {
        "node_id": node.id if node else None,
        "task_status": ch.task_status(inv, "intro_task_status"),
        "shared_with_group": _shared_with_group(inv, node),
    }


def _cohort_public_json(cohort):
    return {
        "name": cohort.name,
        "slug": cohort.slug,
        # The part of the letter everyone invited reads (round 3).
        "about": cohort.about,
        "group_about": cohort.group_about,
        "offers_group": ch.offers_group(cohort),
        "founder": ch.founder_name(cohort),
        "founder_username": ch.founder_username(cohort),
        "free_until": cohort.free_until.isoformat() if cohort.free_until else None,
    }


def _me_json(inv):
    uid = current_user.id
    cohort = db.session.get(Cohort, inv.cohort_id)
    group = ch.offers_group(cohort)
    return {
        "id": inv.id,
        # The person's own link: their letter page.
        "code": inv.code,
        "state": ch.invitation_state(inv),
        "cohort": _cohort_public_json(cohort),
        "letter": inv.get_letter(),
        # The private part, for the account that accepted the invitation
        # only (this route answers the caller's own invitation).
        "letter_private": inv.get_letter_private() or None,
        # Whether a question was prepared for the private reflection; the
        # question itself is only in the reflection's prompt.
        "has_question": bool(inv.first_question),
        # The call is offered once the report step is done.
        "booking_url": (cohort.booking_url
                        if group and (inv.report_sent_at
                                      or inv.report_skipped_at)
                        else None),
        "claimed_at": iso_utc(inv.claimed_at),
        "call_done_at": iso_utc(inv.call_done_at),
        "admitted_at": iso_utc(inv.admitted_at),
        "declined_at": iso_utc(inv.declined_at),
        "closed_at": iso_utc(inv.closed_at),
        "interview": _interview_json(inv, uid),
        "reflection": _interview_json(inv, uid, "reflection"),
        "report": _report_json(inv, uid),
        "intro": _intro_json(inv, uid),
    }


def _my_live_invitation(group=False):
    """The caller's live invitation, or raises CohortError. *group*: a
    step of the group's (the interview, the report, the introduction),
    refused when the cohort offers no group (round 3)."""
    inv = ch.invitation_for_user(current_user.id)
    if inv is None:
        raise ch.CohortError(ch.NO_INVITATION, 404, code="cohort_none")
    if not ch.is_live(inv):
        raise ch.CohortError(ch.NOT_OPEN, 409, code="cohort_not_open")
    if group and not ch.offers_group(db.session.get(Cohort, inv.cohort_id)):
        raise ch.CohortError(ch.NO_GROUP, 409, code="cohort_no_group")
    return inv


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


def _sync_if_member(inv):
    if inv.admitted_at:
        cohort = db.session.get(Cohort, inv.cohort_id)
        if cohort is not None:
            ch.sync_cohort_circles(cohort)


# ── The page at the link (no sign-in) ───────────────────────────────────

@invitation_bp.route("/<code>", methods=["GET"])
def get_invitation(code):
    """The letter page. Opening it is recorded once, as a time; nothing
    else about the visitor. Once accepted the letter is no longer served
    here (the person reads it through /api/cohort/me)."""
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _no_store(_not_found()[0]), 404
    if inv.first_opened_at is None:
        inv.first_opened_at = _now()
        db.session.commit()
    cohort = db.session.get(Cohort, inv.cohort_id)
    state = ch.public_state(inv)
    body = {
        "cohort": {"name": cohort.name, "about": cohort.about},
        "founder": ch.founder_name(cohort),
        "state": state,
        "viewer": _viewer_json(inv),
    }
    if state == "open":
        body["letter"] = inv.get_letter()
        # Whom it is for, so that anyone else at the link is told and
        # offered the waiting list (Peter, 2026-11-30). Null for an
        # invitation made without a handle.
        body["for"] = inv.x_handle
        # Round 3: the letter has a private part, for the invited account
        # once it accepted the invitation. Only that it exists: never its
        # text or its length (the page shows the same placeholder for
        # every invitation). The text comes from GET /api/cohort/me.
        body["has_private"] = bool(inv.letter_private)
    return _no_store(jsonify(body)), 200


def _viewer_json(inv):
    """Who is looking, for the page's buttons: null when nobody is signed
    in; else whether the invitation is theirs, whether they founded the
    group, whether the account is let in, and whether it is on the
    waiting list for having come through an invitation's link. Reads
    only: the GET that answers it changes nothing about the viewer (a
    page elsewhere could make a browser fetch it)."""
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
    """"Not for me". Asks nothing. Before the invitation is accepted
    anyone holding the link may decline it; afterwards only the account
    that accepted it."""
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _no_store(_not_found()[0]), 404
    if inv.declined_at is not None:
        return _no_store(jsonify({"state": "declined"})), 200
    if inv.closed_at is not None:
        return _no_store(jsonify({"error": ch.NOT_OPEN,
                                  "code": "cohort_not_open"})), 409
    if ch.is_claimed(inv) and not (
            current_user.is_authenticated and current_user.id == inv.user_id):
        return _no_store(jsonify({"error": ch.DECLINE_NOT_YOURS,
                                  "code": "cohort_not_yours"})), 403
    # A signed-in account that is not the invited one does not decline
    # someone else's invitation (Peter, 2026-11-30: "Not for me" is the
    # invited person's). Signed out, the page can't tell who is there.
    if current_user.is_authenticated and not ch.invitation_is_for(
            inv, current_user):
        return _no_store(jsonify({"error": ch.DECLINE_NOT_FOR_YOU,
                                  "code": "cohort_not_yours"})), 403
    inv.declined_at = _now()
    _sync_if_member(inv)
    db.session.commit()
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


# The two threads an invited person can start (round 3): the interview
# (only where the cohort offers a group) and the private reflection. Each
# is a private agentic thread of the person's own under a prompt node of
# its key; the AI writes the first message on the person's own model.
SESSIONS = {
    "interview": {
        "key": ch.INTERVIEW_KEY,
        "root": ch.interview_root,
        "compose": ch.compose_interview_prompt,
        "node_id": "interview_node_id",
        "started_at": "interview_started_at",
        "ai_off": ch.AI_OFF_INTERVIEW,
        "group": True,
    },
    "reflection": {
        "key": ch.REFLECTION_KEY,
        "root": ch.reflection_root,
        "compose": ch.compose_reflection_prompt,
        "node_id": "reflection_node_id",
        "started_at": "reflection_started_at",
        "ai_off": ch.AI_OFF_REFLECTION,
        "group": False,
    },
}


@cohort_bp.route("/interview/start", methods=["POST"])
@_error_answers
def start_interview():
    """Start the interview, or answer the one already started. The thread
    is the person's own private agentic thread under a prompt node with
    the key cohort_interview (utils/cohort.compose_interview_prompt), and
    the AI writes the first message, on the person's own model. A thread
    that ends in an AI reply that failed (its opening, or a later reply)
    gets that reply asked for again, under the same parent: the "Try
    again" of /cohort. Refused where the cohort offers no group."""
    return _start_session("interview")


@cohort_bp.route("/reflection/start", methods=["POST"])
@_error_answers
def start_reflection():
    """Start the private reflection (round 3), or answer the one already
    started: as the interview, under the key cohort_first_reflection
    (utils/cohort.compose_reflection_prompt), whose first message asks
    the question stored on the invitation word for word, or the default.
    Open whether or not the cohort offers a group."""
    return _start_session("reflection")


def _start_session(kind):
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

    session = SESSIONS[kind]
    inv = _my_live_invitation(group=session["group"])
    user = current_user
    data = request.get_json(silent=True) or {}
    mode = data.get("mode") or "text"
    if mode not in ("text", "voice"):
        return jsonify({"error": "mode must be text or voice"}), 400
    if not account_allows_ai(user):
        return jsonify({"error": session["ai_off"],
                        "code": "ai_usage_none"}), 403
    if mode == "voice" and not user.has_voice_mode:
        return jsonify({"error": "Voice mode is not available on this "
                                 "account. Choose text.",
                        "code": "voice_unavailable"}), 403

    root = session["root"](inv, user.id)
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
            return jsonify({
                "created": False,
                f"{kind}_node_id": root.id,
                "opening_node_id": None,
                "task_id": None,
                "mode": mode,
                "open": _open_paths(tip),
            }), 200

    cohort = db.session.get(Cohort, inv.cohort_id)
    ai_usage = user.default_ai_usage
    created = root is None
    if created:
        text = session["compose"](user.id, cohort, inv, mode)
        version = ch.interview_prompt_version(user.id, text,
                                              key=session["key"])
        root = Node(user_id=user.id, human_owner_id=user.id, parent_id=None,
                    node_type="user", privacy_level="private",
                    ai_usage=ai_usage)
        db.session.add(root)
        db.session.flush()
        attach_context_artifacts(root.id, user.id, prompt_record=version)
        setattr(inv, session["node_id"], root.id)
        if getattr(inv, session["started_at"]) is None:
            setattr(inv, session["started_at"], _now())
    model_id = pick_model_for_generation(None if created else root, user)
    body = {"created": created, f"{kind}_node_id": root.id, "mode": mode}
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
        body.update(opening_node_id=None, task_id=None, llm_error=str(e),
                    open=None)
        return jsonify(body), 202
    except (ThreadTooLong, TooManyReplies) as e:
        db.session.commit()
        body.update(opening_node_id=None, task_id=None, open=None,
                    **reply_skipped_fields(e))
        return jsonify(body), 202
    db.session.commit()
    body.update(opening_node_id=llm_node.id, task_id=task_id,
                open=_open_paths(llm_node))
    return jsonify(body), 202


def _billed_call_refusal(user):
    """The answer for a draft the account may not have now: No AI, no AI
    replies (payments on, no paid set), or over its spend cap."""
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import spend_cap_response, user_is_capped
    from backend.utils.subscriptions import (
        ai_replies_allowed, subscription_required_response)
    if not account_allows_ai(user):
        return jsonify({"error": ch.AI_OFF, "code": "ai_usage_none"}), 403
    if not ai_replies_allowed(user):
        return subscription_required_response(user)
    if user_is_capped(user):
        return spend_cap_response(user)
    return None


def _dispatch(task, inv, field):
    """Queue *task* for *inv*: the status moves to pending in one
    conditional update (ch.start_task), so a double click queues one
    draft; the task gets the request's stamp and acts only for it. A
    queue that can't be reached fails the status loudly. Returns None when
    queued, or the answer to give."""
    stamp = ch.start_task(inv, field)
    if stamp is None:
        return "running"
    try:
        task.delay(inv.id, ch.stamp_of(stamp))
    except Exception:  # noqa: BLE001 - reported to the person
        import logging
        logging.getLogger(__name__).exception(
            "cohort draft for invitation %s could not be queued", inv.id)
        setattr(inv, field, ch.FAILED)
        db.session.commit()
        return jsonify({"error": "Loore could not start the draft. Try "
                                 "again in a moment."}), 503
    return None


@cohort_bp.route("/report/draft", methods=["POST"])
@_error_answers
def draft_report():
    """Draft the report from the person's own interview thread, into a new
    private node of theirs. Re-running replaces nothing: with a report
    already there it answers that one, unless ``regenerate`` asks for a
    new draft (only while nothing is shared with the founder; the old one
    stays among their entries). A new draft discards the redactions made
    on the old one, so with redactions there ``regenerate`` also needs
    ``discard_redactions`` (the page's confirm); they go when the new
    draft is saved. ``blank``: no model call and no draft; the person
    writes what they want the founder to know in the free section."""
    from backend.tasks.cohort_report import draft_cohort_report
    inv = _my_live_invitation(group=True)
    user = current_user
    data = request.get_json(silent=True) or {}
    regenerate = data.get("regenerate") is True
    blank = data.get("blank") is True
    # A draft whose worker died reads as failed, so asking again works.
    if ch.expire_stale_task(inv, "report_task_status"):
        db.session.commit()
    report = _own_alive(inv.report_node_id, user.id)
    sent = _sent_node(inv, user.id)
    if sent is not None and _shared_with_founder(inv, sent):
        raise ch.CohortError(ch.REPORT_SENT, 409, code="cohort_report_sent")
    if inv.report_task_status in ch.RUNNING:
        return jsonify({"report": _report_json(inv, user.id)}), 202
    if report is not None and not regenerate:
        return jsonify({"report": _report_json(inv, user.id)}), 200
    if blank and report is None and inv.report_task_status == ch.DONE:
        return jsonify({"report": _report_json(inv, user.id)}), 200
    if (report is not None and ch.stored_redactions(inv, report)
            and data.get("discard_redactions") is not True):
        raise ch.CohortError(ch.REDACTIONS_EXIST, 409,
                             code="cohort_redactions_exist")
    if report is not None or blank:
        # A new draft over the old one (or none): taken through the
        # report's locked state; with redactions kept, on the state the
        # page showed (``version``), so none made after the confirm opened
        # is discarded unseen.
        state = _locked_state(inv, user.id, data.get("version"),
                              check="redactions")
        inv = state.inv
        # Read again under the lock: redactions made meanwhile need the
        # confirm as well.
        if inv.report_redactions and data.get("discard_redactions") is not True:
            raise ch.CohortError(ch.REDACTIONS_EXIST, 409,
                                 code="cohort_redactions_exist")
    if blank:
        # No AI, or by choice: no draft; the free section is the report.
        ch.replace_draft(inv, None)
        inv.report_written_by_model = False
        inv.report_drafted_at = _now()
        inv.report_task_status = ch.DONE
        db.session.commit()
        return jsonify({"report": _report_json(inv, user.id)}), 201
    if ch.interview_root(inv, user.id) is None:
        raise ch.CohortError(ch.INTERVIEW_FIRST, 409,
                             code="cohort_interview_first")
    refused = _billed_call_refusal(user)
    if refused is not None:
        return refused
    failed = _dispatch(draft_cohort_report, inv, "report_task_status")
    if failed is not None and failed != "running":
        return failed
    return jsonify({"report": _report_json(inv, user.id)}), 202


@cohort_bp.route("/report", methods=["GET"])
@_error_answers
def get_report():
    """The draft's status and node ids; the draft's text and its
    redactions come from GET /report/redaction."""
    inv = ch.invitation_for_user(current_user.id)
    if inv is None:
        raise ch.CohortError(ch.NO_INVITATION, 404, code="cohort_none")
    cohort = db.session.get(Cohort, inv.cohort_id)
    return jsonify({"report": _report_json(inv, current_user.id),
                    "founder": ch.founder_name(cohort),
                    "founder_username": ch.founder_username(cohort)}), 200


def _redaction_state(inv, user_id, cleared=False):
    """The redaction page's state, for the person only: their draft's
    text, the ranges blacked out on it, the free section, and the
    version token a change or a send must name. Reads their own draft and
    free section (this route answers only the caller's own invitation)."""
    draft = _own_alive(inv.report_node_id, user_id)
    free = _own_alive(inv.report_free_node_id, user_id)
    sent = _sent_node(inv, user_id)
    return {
        "text": draft.get_content() if draft is not None else None,
        "ranges": [list(r) for r in ch.stored_redactions(inv, draft)],
        "free_text": free.get_content() if free is not None else "",
        "version": ch.redaction_version(inv, draft, free),
        "draft_node_id": draft.id if draft else None,
        "written_by_loore": bool(draft is not None
                                 and inv.report_written_by_model),
        "shared_with_founder": _shared_with_founder(inv, sent),
        # The draft was edited elsewhere since the redactions were set:
        # they no longer fit it and were dropped (the page says so once).
        "cleared": cleared,
    }


@cohort_bp.route("/report/redaction", methods=["GET"])
@_error_answers
def get_redaction():
    """The draft with its redactions and the free section, for the person
    to read and black out (round 3). The person's own invitation only."""
    inv = _my_live_invitation(group=True)
    cleared = ch.repair_report(inv, current_user.id)
    db.session.commit()
    return jsonify({"redaction": _redaction_state(
        inv, current_user.id, cleared)}), 200


@cohort_bp.route("/report/redaction", methods=["PUT"])
@_error_answers
def put_redaction():
    """Change the redactions or the free section. Body: ``version`` (the
    token of the state the page shows; another one answers 409 with the
    current state), and any of ``add`` ([start, end]: black out that
    part), ``ranges`` (the whole list: Restore and Restore everything)
    and ``free_text``. Offsets are code points of the draft's text; a
    range that does not fit it is refused. Ranges are cut to what may be
    blacked out (never a line break or a line's markdown markers) and
    merged where they overlap or touch. Refused while the founder can
    read the report: take it back first."""
    inv = _my_live_invitation(group=True)
    user = current_user
    data = request.get_json(silent=True) or {}
    state = _locked_state(inv, user.id, data.get("version"))
    inv, draft, free = state.inv, state.draft, state.free
    sent = _sent_node(inv, user.id)
    if sent is not None and _shared_with_founder(inv, sent):
        raise ch.CohortError(ch.REPORT_SENT_TAKE_BACK, 409,
                             code="cohort_report_sent")
    if "add" in data or "ranges" in data:
        if draft is None:
            raise ch.CohortError(ch.NO_DRAFT, 409, code="cohort_no_draft")
        text = draft.get_content() or ""
        current = ch.redactions_for_send(inv, draft, state.draft_base)
        if "ranges" in data:
            ranges = ch.normalize_redactions(text, data.get("ranges"))
        else:
            ranges = ch.normalize_redactions(
                text, [list(r) for r in current] + [data.get("add")])
        if ranges != current:
            ch.set_redactions(inv, ranges, state.draft_base)
    if "free_text" in data:
        _save_free_text(inv, user, data.get("free_text"), free)
    db.session.commit()
    return jsonify({"redaction": _redaction_state(inv, user.id)}), 200


class _Locked:
    """A report's state as one request holds it: the invitation, the
    draft and the free section, each read under its row lock, and the
    two draft_base values computed once from those rows."""

    def __init__(self, inv, draft, free, draft_base, free_base):
        self.inv, self.draft, self.free = inv, draft, free
        self.draft_base, self.free_base = draft_base, free_base


def _locked_state(inv, user_id, version, check=True):
    """The one place a report's state is taken for a change, a Send, a
    take-back or a new draft. In this order: (1) the invitation's row is
    held until the request commits, and read again; (2) the draft and the
    free section it names are read again under their row locks; (3) each
    must still be the person's own and alive; (4) the version token and
    the draft's version are computed from those rows and must be the
    page's (*version*), and the redactions kept must belong to that
    version of the draft (a kept version with no draft, or redactions
    without a version, refuse too). Then the redaction counter is claimed
    in one conditional update, and the invitation must still name the
    same draft and free section. *check* False (a take-back), or
    "redactions" with none kept (a new draft over none): no token is
    asked for, the rest holds. Any
    difference refuses with the state now (CohortError), after putting
    the page's state right (ch.repair_report). Returns _Locked."""
    def refuse():
        db.session.rollback()
        db.session.refresh(inv)
        # The page's state put right (what was forgotten is flushed
        # already by the reads that follow it): committed either way.
        ch.repair_report(inv, user_id)
        db.session.commit()
        raise ch.CohortError(ch.REPORT_CHANGED, 409,
                             code="cohort_report_changed",
                             redaction=_redaction_state(inv, user_id))

    inv = ch.lock_invitation(inv)
    draft_id, free_id = inv.report_node_id, inv.report_free_node_id
    draft, free = ch.lock_node(draft_id), ch.lock_node(free_id)
    if draft_id and not ch.own_node(draft, user_id):
        refuse()
    if free_id and not ch.own_node(free, user_id):
        refuse()
    draft_base = ch.draft_base(draft) if draft is not None else None
    free_base = ch.draft_base(free) if free is not None else None
    seen = inv.report_redaction_rev
    if check == "redactions":
        # A new draft: the page's state is needed only when it discards
        # redactions (as they are now, under the lock).
        check = bool(inv.report_redactions or inv.report_redaction_base)
    if check:
        if version != ch.redaction_token(seen, draft_base, free_base):
            refuse()
        stored = inv.report_redaction_base
        if (stored is not None and stored != draft_base) or (
                inv.report_redactions and stored is None):
            refuse()
    if not ch.claim_redaction_rev(inv, seen):
        refuse()
    if (inv.report_node_id != draft_id
            or inv.report_free_node_id != free_id):
        refuse()
    return _Locked(inv, draft, free, draft_base, free_base)


def _save_free_text(inv, user, value, node):
    """The free section, the person's own words: a private node of
    theirs (*node*, the locked row, or None), made when it first holds
    text, written as typed. Emptied, it goes. Raises CohortError for a
    value that is not text or too long."""
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > ch.MAX_FREE_CHARS:
        raise ch.CohortError(
            f"Anything else can have up to {ch.MAX_FREE_CHARS:,} "
            "characters.", 400, code="cohort_free_text")
    from backend.utils.tokens import approximate_token_count
    if not value.strip():
        if node is not None:
            node.set_content("")
            node.deleted_at = _now()
        inv.report_free_node_id = None
    elif node is None:
        node = Node(user_id=user.id, human_owner_id=user.id, parent_id=None,
                    node_type="user", privacy_level="private",
                    ai_usage=user.default_ai_usage or "chat",
                    token_count=approximate_token_count(value))
        node.set_content(value)
        db.session.add(node)
        db.session.flush()
        inv.report_free_node_id = node.id
    else:
        node.set_content(value)
        node.token_count = approximate_token_count(value)
    ch.bump_redaction_rev(inv)


def _strictest_ai_usage(nodes):
    """What a model may do with a text built from *nodes*: nothing when
    any of them is set to No AI, else Chat at most."""
    from backend.utils.privacy import AI_ALLOWED
    if any(n.ai_usage not in AI_ALLOWED for n in nodes):
        return "none"
    return "chat"


def _write_sent_node(inv, user, text, sources):
    """A new private node of the person's own holding *text*, the report
    to share: every Send makes a new one, so nothing made from an earlier
    text (audio read aloud, versions, an embedding) is ever attached to
    what the founder reads next. The copy an earlier Send made, taken
    back since (shared with nobody, nothing under it), goes: the person's
    report is their draft, and the copy was only what was sent. Flushes."""
    from backend.models import NodeReader
    from backend.utils.node_deletion import soft_delete_node
    from backend.utils.privacy import strongest_input
    from backend.utils.tokens import approximate_token_count
    old = _own_alive(inv.report_sent_node_id, user.id)
    if (old is not None and old.id != inv.report_node_id
            and old.privacy_level == "private"
            and NodeReader.query.filter_by(node_id=old.id).first() is None
            and NodeCircle.query.filter_by(node_id=old.id).first() is None
            and Node.query.filter(Node.parent_id == old.id).first() is None):
        soft_delete_node(old.id, user.id, with_descendants=False)
    node = Node(user_id=user.id, human_owner_id=user.id, parent_id=None,
                node_type="user", privacy_level="private",
                ai_usage=_strictest_ai_usage(sources),
                unlicensed_input=strongest_input(
                    s.unlicensed_input for s in sources),
                token_count=approximate_token_count(text))
    node.set_content(text)
    db.session.add(node)
    db.session.flush()
    return node


@cohort_bp.route("/report/send", methods=["POST"])
@_error_answers
def send_report():
    """"Send to <founder>" (round 3): the server builds the report from
    the person's draft, the redactions kept for it and the free section
    (every redacted character a bar, line breaks kept; the free section
    word for word under its heading), writes it into a node of the
    person's own, and shares that node with exactly one named reader,
    the cohort's founder, through the Circles audience step every share
    takes (routes/nodes.share_entry). The draft itself is never shared,
    so the text under a redaction never reaches him. Body: ``version``,
    the token of the state the page showed (another one answers 409).
    The person takes it back as any share: by setting it to Only me."""
    from backend.routes.nodes import share_entry
    inv = _my_live_invitation(group=True)
    user = current_user
    data = request.get_json(silent=True) or {}
    # One transaction: the invitation's, the draft's and the free
    # section's rows held, the token checked against them, the text built
    # from exactly that draft and its redactions, the founder's copy
    # written and shared. Any doubt: refused, and the person looks again.
    state = _locked_state(inv, user.id, data.get("version"))
    inv, draft, free = state.inv, state.draft, state.free
    sent = _sent_node(inv, user.id)
    if sent is not None and _shared_with_founder(inv, sent):
        raise ch.CohortError(ch.REPORT_SENT_TAKE_BACK, 409,
                             code="cohort_report_sent")
    if ch.task_status(inv, "report_task_status") in ch.RUNNING:
        raise ch.CohortError(ch.DRAFTING_NOW, 409, code="cohort_drafting")
    if draft is None and free is None and not inv.report_task_status:
        raise ch.CohortError(ch.NO_REPORT, 409, code="cohort_no_report")
    try:
        ranges = ch.redactions_for_send(inv, draft, state.draft_base)
    except ch.CohortError as e:
        e.extra["redaction"] = _redaction_state(inv, user.id)
        raise
    text = ch.report_text_to_send(
        draft.get_content() if draft is not None else "", ranges,
        free.get_content() if free is not None else "")
    if not text.strip():
        raise ch.CohortError(ch.REPORT_NOTHING_TO_SEND, 400,
                             code="cohort_report_empty")
    cohort = db.session.get(Cohort, inv.cohort_id)
    founder = (db.session.get(User, cohort.owner_user_id)
               if cohort.owner_user_id else None)
    if founder is None or founder.deleted_at is not None:
        raise ch.CohortError("This group has no founder to send it to.",
                             409, code="cohort_no_founder")
    node = _write_sent_node(inv, user, text,
                            [n for n in (draft, free) if n is not None])
    inv.report_sent_node_id = node.id
    inv.report_sent_at = _now()
    answer, status = share_entry(node, user, {
        "circle_ids": [], "circle_usernames": [founder.username]})
    if status != 200:
        db.session.rollback()
        return answer, status
    db.session.commit()
    return jsonify({"report": _report_json(inv, user.id),
                    "booking_url": cohort.booking_url}), 200


@cohort_bp.route("/report/skip", methods=["POST"])
@_error_answers
def skip_report():
    """"Send nothing" (an earlier round's; the page no longer offers it):
    nothing is shared, and nothing more is asked."""
    inv = _my_live_invitation(group=True)
    sent = _sent_node(inv, current_user.id)
    if sent is not None and _shared_with_founder(inv, sent):
        raise ch.CohortError(ch.REPORT_SENT_SKIP, 409,
                             code="cohort_report_sent")
    inv.report_skipped_at = _now()
    db.session.commit()
    cohort = db.session.get(Cohort, inv.cohort_id)
    return jsonify({"report": _report_json(inv, current_user.id),
                    "booking_url": cohort.booking_url}), 200


@cohort_bp.route("/report/take_back", methods=["POST"])
@_error_answers
def take_back_report():
    """"Take it back": the report as sent goes back to Only me, so the
    founder can no longer open it, with the same steps as the author's
    own edit to Only me (utils/cohort._release_entries does the same).
    A take-back only ever narrows who reads it, so nothing stops it: no
    token, and nothing about the draft or the free section is checked
    (only the invitation's and the sent node's rows are held). The draft
    and its redactions stay."""
    from backend.utils import circles as cz
    from backend.utils.privacy import PrivacyLevel
    inv = _my_live_invitation(group=True)
    # Narrowing access is never refused: only the invitation's row and the
    # sent node's are held, whatever became of the draft or the free
    # section (deleted, edited, stale redactions).
    inv = ch.lock_invitation(inv)
    sent = _sent_node(inv, current_user.id)
    if sent is not None:
        sent = ch.lock_node(sent.id)
    if sent is not None and sent.privacy_level != PrivacyLevel.PRIVATE.value:
        sent.set_privacy_level(PrivacyLevel.PRIVATE.value)
        cz.leave_audience(sent)
    db.session.commit()
    return jsonify({"report": _report_json(inv, current_user.id)}), 200


@cohort_bp.route("/profile-seen", methods=["POST"])
@_error_answers
def profile_seen():
    """The banner about the prepared profile is done with (round 3): the
    person opened their profile page or dismissed it. Once, for good."""
    inv = ch.invitation_for_user(current_user.id)
    if inv is None:
        raise ch.CohortError(ch.NO_INVITATION, 404, code="cohort_none")
    if inv.profile_banner_done_at is None:
        inv.profile_banner_done_at = _now()
        db.session.commit()
    return jsonify(ch.profile_banner_fields(inv, current_user)), 200


def _admitted_invitation():
    inv = _my_live_invitation(group=True)
    if not inv.admitted_at:
        raise ch.CohortError(ch.MEMBERS_ONLY, 403, code="cohort_members_only")
    return inv


@cohort_bp.route("/intro/draft", methods=["POST"])
@_error_answers
def draft_intro():
    """Draft a short introduction for the group from the current text of
    the member's report (their edited version, never the interview), into
    a new private node of theirs."""
    from backend.tasks.cohort_report import draft_cohort_intro
    from backend.utils.privacy import AI_ALLOWED
    inv = _admitted_invitation()
    user = current_user
    if ch.expire_stale_task(inv, "intro_task_status"):
        db.session.commit()
    intro = _own_alive(inv.intro_node_id, user.id)
    if intro is not None and _shared_with_group(inv, intro):
        raise ch.CohortError("Your introduction is already shared with the "
                             "group.", 409, code="cohort_intro_shared")
    if inv.intro_task_status in ch.RUNNING:
        return jsonify({"intro": _intro_json(inv, user.id)}), 202
    # The report as it was sent, never the draft (round 3), read under
    # the invitation's and its own row locks.
    inv = ch.lock_invitation(inv)
    report = _sent_node(inv, user.id)
    report = ch.lock_node(report.id) if report is not None else None
    if report is None or not ch.own_node(report, user.id) \
            or not _shared_with_founder(inv, report) \
            or not ch.intro_source_text(report):
        raise ch.CohortError(ch.NO_REPORT_FOR_INTRO, 409,
                             code="cohort_no_report")
    if report.ai_usage not in AI_ALLOWED:
        raise ch.CohortError(ch.REPORT_AI_OFF, 403, code="ai_usage_none")
    refused = _billed_call_refusal(user)
    if refused is not None:
        return refused
    failed = _dispatch(draft_cohort_intro, inv, "intro_task_status")
    if failed is not None and failed != "running":
        return failed
    return jsonify({"intro": _intro_json(inv, user.id)}), 202


@cohort_bp.route("/intro", methods=["GET"])
@_error_answers
def get_intro():
    inv = _my_live_invitation(group=True)
    return jsonify({"intro": _intro_json(inv, current_user.id)}), 200


@cohort_bp.route("/intro", methods=["POST"])
@_error_answers
def set_intro():
    """Mark one of the member's own entries as their introduction. It must
    be shared with their group circle; ``share: true`` shares it there in
    the same call (added to whatever it is shared with already)."""
    from backend.models import NodeReader
    from backend.routes.nodes import share_entry
    inv = _admitted_invitation()
    user = current_user
    data = request.get_json(silent=True) or {}
    try:
        node_id = int(data.get("node_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "node_id is required"}), 400
    node = db.session.get(Node, node_id)
    if node is None or node.deleted_at is not None:
        return _not_found()
    if not ch.own_node(node, user.id) or node.is_system_prompt:
        raise ch.CohortError(ch.NOT_YOURS, 403, code="cohort_not_yours")
    cohort = db.session.get(Cohort, inv.cohort_id)
    circle = ch.group_circle(cohort)
    if circle is None or ch.member_group_circle(circle.id, user.id) is None:
        ch.sync_cohort_circles(cohort)
        db.session.commit()
        circle = ch.group_circle(cohort)
    if circle is None:
        raise ch.CohortError(ch.NO_GROUP_CIRCLE, 409,
                             code="cohort_no_group_circle")
    if data.get("share") is True and not _shared_with_group(inv, node):
        from backend.utils.circles import is_shared_entry
        circle_ids, names = [circle.id], []
        if is_shared_entry(node):
            circle_ids += [cid for (cid,) in db.session.query(
                NodeCircle.circle_id).filter_by(node_id=node.id)
                if cid != circle.id]
            names = [n for (n,) in db.session.query(User.username).join(
                NodeReader, NodeReader.user_id == User.id).filter(
                NodeReader.node_id == node.id)]
        answer, status = share_entry(node, user, {
            "circle_ids": circle_ids, "circle_usernames": names})
        if status != 200:
            return answer, status
    if not _shared_with_group(inv, node):
        raise ch.CohortError(ch.INTRO_NOT_SHARED, 409,
                             code="cohort_intro_not_shared")
    inv.intro_node_id = node.id
    db.session.commit()
    return jsonify({"intro": _intro_json(inv, user.id)}), 200


@cohort_bp.route("/page", methods=["GET"])
@_error_answers
def group_page():
    """The group page, for its members (admitted, or the founder):
    ``?cohort=<slug>`` picks one; without it the caller's own."""
    from backend.routes.circles import _last_repliers, _title_and_preview
    from backend.utils.encryption import prefetch_deks
    from backend.utils.privacy import can_user_access_node
    uid = current_user.id
    slug = request.args.get("cohort")
    cohort = None
    if slug:
        cohort = Cohort.query.filter_by(slug=slug).first()
    else:
        inv = ch.invitation_for_user(uid)
        if ch.is_live(inv) and inv.admitted_at:
            cohort = db.session.get(Cohort, inv.cohort_id)
        else:
            owned = ch.owned_cohorts(uid)
            cohort = owned[0] if owned else None
    if cohort is None or not ch.is_member(cohort, uid):
        raise ch.CohortError(ch.MEMBERS_ONLY, 403, code="cohort_members_only")
    if not ch.offers_group(cohort):
        raise ch.CohortError(ch.NO_GROUP, 409, code="cohort_no_group")

    members = ch.member_ids(cohort)
    users = {u.id: u for u in User.query.filter(User.id.in_(members))}
    intros = {}
    for inv in CohortInvitation.query.filter(
            CohortInvitation.cohort_id == cohort.id,
            CohortInvitation.user_id.in_(members),
            CohortInvitation.intro_node_id.isnot(None)):
        node = db.session.get(Node, inv.intro_node_id)
        if (ch.own_node(node, inv.user_id) and _shared_with_group(inv, node)
                and can_user_access_node(node, uid)):
            intros[inv.user_id] = node.id
    owner_id = cohort.owner_user_id
    member_rows = sorted(
        ({"username": u.username, "intro_node_id": intros.get(u.id),
          "is_founder": u.id == owner_id} for u in users.values()),
        key=lambda m: (not m["is_founder"], m["username"].lower()))

    entries = ch.page_entries(cohort, uid)
    nodes = [n for n, _ in entries]
    prefetch_deks(n.content for n in nodes)
    repliers = _last_repliers([n.id for n in nodes])
    owners = {n.human_owner_id or n.user_id for n in nodes}
    names = dict(db.session.query(User.id, User.username).filter(
        User.id.in_(owners))) if owners else {}
    entry_rows = []
    for n, shared_at in entries:
        title, preview = _title_and_preview(n.get_content())
        entry_rows.append({
            "node_id": n.id,
            "author_username": names.get(n.human_owner_id or n.user_id),
            "shared_at": iso_utc(shared_at),
            "created_at": iso_utc(n.created_at),
            "title": title,
            "preview": preview,
            "last_reply_by": repliers.get(n.id),
        })
    circle = ch.group_circle(cohort)
    return jsonify({
        "cohort": {
            "id": cohort.id, "slug": cohort.slug, "name": cohort.name,
            "about": cohort.about,
            "group_about": cohort.group_about,
            "founder": ch.founder_name(cohort),
            "founder_username": ch.founder_username(cohort),
            "question": cohort.question,
            "question_set_at": iso_utc(cohort.question_set_at),
            "next_call_at": iso_utc(cohort.next_call_at),
            "call_url": cohort.call_url,
            "free_until": (cohort.free_until.isoformat()
                           if cohort.free_until else None),
        },
        "is_founder": uid == owner_id,
        "circle_id": circle.id if circle else None,
        "members": member_rows,
        "entries": entry_rows,
    }), 200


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
        "about": cohort.about,
        "founder_name": cohort.founder_name,
        "founder": ch.founder_name(cohort),
        "booking_url": cohort.booking_url,
        "call_url": cohort.call_url,
        "next_call_at": iso_utc(cohort.next_call_at),
        "question": cohort.question,
        "question_set_at": iso_utc(cohort.question_set_at),
        "free_until": (cohort.free_until.isoformat()
                       if cohort.free_until else None),
        "created_at": iso_utc(cohort.created_at),
        "group_about": cohort.group_about,
        "offers_group": ch.offers_group(cohort),
        "state_counts": counts,
    }


_TIMESTAMPS = ("created_at", "first_opened_at", "claimed_at",
               "reflection_started_at", "interview_started_at",
               "report_drafted_at", "report_sent_at",
               "report_skipped_at", "call_done_at", "admitted_at",
               "declined_at", "closed_at")


def _admin_invitation_json(inv):
    """States, timestamps and the founder's own letter, with its private
    part and the reflection's question (he wrote them; these routes are
    his alone). No node id, no node text, nothing the person wrote."""
    user = db.session.get(User, inv.user_id) if inv.user_id else None
    out = {
        "id": inv.id,
        "x_handle": inv.x_handle,
        "username": user.username if user else None,
        "state": ch.invitation_state(inv),
        "link": f"/invitation/{inv.code}",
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


def _url(data, key):
    value = _text(data, key, MAX_URL_CHARS)
    if value is not None and not value.startswith(("https://", "http://")):
        raise _BadField(f"{key} must start with https://")
    return value


def _when(data, key):
    value = data.get(key)
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise _BadField(f"{key} must be an ISO date and time.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise _BadField(f"{key} must be an ISO date and time.")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _day(data, key):
    value = data.get(key)
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise _BadField(f"{key} must be a date (YYYY-MM-DD).")


_COHORT_FIELDS = ("name", "about", "founder_name", "booking_url", "call_url",
                  "next_call_at", "question", "free_until", "group_about",
                  "offers_group")


def _apply_cohort_fields(cohort, data, creating=False):
    """Set the fields *data* carries (all of them when creating). Raises
    _BadField."""
    for key in _COHORT_FIELDS:
        if not creating and key not in data:
            continue
        if key == "name":
            name = " ".join((_text(data, "name", MAX_NAME_CHARS,
                                   required=True) or "").split())
            cohort.name = name
        elif key == "about":
            cohort.about = _text(data, key, MAX_ABOUT_CHARS)
        elif key == "founder_name":
            cohort.founder_name = _text(data, key, MAX_FOUNDER_NAME_CHARS)
        elif key in ("booking_url", "call_url"):
            setattr(cohort, key, _url(data, key))
        elif key == "next_call_at":
            cohort.next_call_at = _when(data, key)
        elif key == "question":
            question = _text(data, key, MAX_QUESTION_CHARS)
            if question != cohort.question:
                cohort.question = question
                cohort.question_set_at = _now() if question else None
        elif key == "free_until":
            cohort.free_until = _day(data, key)
        elif key == "group_about":
            cohort.group_about = _text(data, key, MAX_GROUP_ABOUT_CHARS)
        elif key == "offers_group":
            value = data.get(key, True)
            if value is None:
                value = True
            if not isinstance(value, bool):
                raise _BadField("offers_group must be true or false.")
            cohort.offers_group = value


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
    cohort = _owned_cohort_or_404(cohort_id)
    data = request.get_json(silent=True) or {}
    old_name, old_free_until = cohort.name, cohort.free_until
    try:
        _apply_cohort_fields(cohort, data)
    except _BadField as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    if cohort.name != old_name:
        # The circle Loore keeps for the group carries its name.
        ch.sync_cohort_circles(cohort)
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
    return jsonify({"invitations": [_admin_invitation_json(i)
                                    for i in rows],
                    "came_through": came}), 200


@cohort_admin_bp.route("/<int:cohort_id>/invitations", methods=["POST"])
@_error_answers
def admin_create_invitation(cohort_id):
    """An invitation for an X handle, with the founder's letter. The
    handle is approved through the admin whitelist's own function, so
    the person's X sign-in finds or creates an approved account. Loore
    sends nothing: the founder sends the link himself. Without
    ``x_handle`` any signed-in account holding the link may accept it
    (for trying it locally)."""
    cohort = _owned_cohort_or_404(cohort_id)
    data = request.get_json(silent=True) or {}
    try:
        letter = _text(data, "letter", MAX_LETTER_CHARS, required=True)
        private = _text(data, "letter_private", MAX_LETTER_CHARS)
        question = _text(data, "first_question", MAX_FIRST_QUESTION_CHARS)
    except _BadField as e:
        return jsonify({"error": str(e)}), 400
    handle = ch.clean_handle(data.get("x_handle")
                             if isinstance(data.get("x_handle"), str) else "")
    if not handle and not current_app.config.get(
            "COHORT_ALLOW_OPEN_INVITATIONS", False):
        # Without a handle, whoever opens the link first would accept it.
        return jsonify({"error": "An invitation needs the person's X "
                                 "handle.",
                        "code": "cohort_handle_required"}), 400
    x_id = None
    if handle:
        if CohortInvitation.query.filter_by(
                cohort_id=cohort.id, x_handle=handle).first() is not None:
            return jsonify({"error": f"There is already an invitation for "
                                     f"@{handle} in this group."}), 409
        _user, x_id = ch.prepare_invited_account(
            handle, x_lookup=data.get("x_lookup") is True,
            payer_id=current_user.id)
    inv = CohortInvitation(cohort_id=cohort.id, code=ch.new_code(),
                           x_handle=handle or None, x_id=x_id)
    inv.set_letter(letter)
    inv.set_letter_private(private)
    inv.set_first_question(question)
    db.session.add(inv)
    db.session.commit()
    body = _admin_invitation_json(inv)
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
    _cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    if not ch.is_live(inv):
        return jsonify({"error": ch.NOT_OPEN, "code": "cohort_not_open"}), 409
    if ch.is_claimed(inv):
        return jsonify({"error": "The letter can't be changed after the "
                                 "invitation was accepted.",
                        "code": "cohort_claimed"}), 409
    data = request.get_json(silent=True) or {}
    try:
        if "letter" in data or not data:
            inv.set_letter(_text(data, "letter", MAX_LETTER_CHARS,
                                 required=True))
        if "letter_private" in data:
            inv.set_letter_private(_text(data, "letter_private",
                                         MAX_LETTER_CHARS))
        if "first_question" in data:
            inv.set_first_question(_text(data, "first_question",
                                         MAX_FIRST_QUESTION_CHARS))
    except _BadField as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv)}), 200


def _needs_claimed_live(inv):
    if not ch.is_live(inv):
        return jsonify({"error": ch.NOT_OPEN, "code": "cohort_not_open"}), 409
    # Round 3: a cohort without a group has no call and no admission.
    if not ch.offers_group(db.session.get(Cohort, inv.cohort_id)):
        return jsonify({"error": ch.NO_GROUP, "code": "cohort_no_group"}), 409
    if inv.user_id is None:
        return jsonify({"error": "Nobody has accepted this invitation yet.",
                        "code": "cohort_not_claimed"}), 409
    return None


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/call_done",
    methods=["POST"])
@_error_answers
def admin_call_done(cohort_id, invitation_id):
    _cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    refused = _needs_claimed_live(inv)
    if refused:
        return refused
    if inv.call_done_at is None:
        inv.call_done_at = _now()
        db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv)}), 200


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/admit",
    methods=["POST"])
@_error_answers
def admin_admit(cohort_id, invitation_id):
    """Admit: the person joins the group: they are added to the group's
    circle, the founder's, which every member shares with
    (sync_cohort_circles)."""
    cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    refused = _needs_claimed_live(inv)
    if refused:
        return refused
    if inv.admitted_at is None:
        inv.admitted_at = _now()
        db.session.flush()
        ch.sync_cohort_circles(cohort)
        db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv)}), 200


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/reopen",
    methods=["POST"])
@_error_answers
def admin_reopen(cohort_id, invitation_id):
    """Undo a "Not for me" given before anyone accepted the invitation (a
    click by mistake, or by someone the link was passed to): the link
    shows the letter again. An invitation accepted once, or closed by the
    founder, stays as it is. Loore tells nobody."""
    _cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    if inv.declined_at is None or inv.closed_at is not None \
            or ch.is_claimed(inv):
        return jsonify({"error": "Only an invitation declined before anyone "
                                 "accepted it can be reopened.",
                        "code": "cohort_not_reopenable"}), 409
    inv.declined_at = None
    db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv)}), 200


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/close",
    methods=["POST"])
@_error_answers
def admin_close(cohort_id, invitation_id):
    """Close: the invitation ends (a person not admitted, or a member who
    leaves). A member is taken out of the group's circle, and what they
    shared with it that nobody else reads goes back to Only me. Loore
    tells nobody."""
    cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    if inv.closed_at is None and inv.declined_at is None:
        inv.closed_at = _now()
        db.session.flush()
        if inv.admitted_at:
            ch.sync_cohort_circles(cohort)
        db.session.commit()
    return jsonify({"invitation": _admin_invitation_json(inv)}), 200
