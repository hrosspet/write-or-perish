"""First letters' routes (experiment, dark behind COHORT_V1: every route
here answers 404 while it is off). The API, field by field, is in
docs/experiments/FIRST-LETTERS.md.

* invitation_bp (/api/invitation): the page at the link, no sign-in.
* cohort_bp (/api/cohort): the invited person, signed in: their letter,
  accepting it, the private reflection.
* cohort_admin_bp (/api/admin/cohorts): the founder's routes. They answer
  states, timestamps and the founder's own letters: never a node's text,
  never the id of the reflection.

A letter's preview cards and their pictures are routes/letter_cards.py
(also under /api/invitation), served per letter.

Nobody but the author gets a path to the reflection.
"""
from datetime import date, datetime

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from backend.extensions import db
from backend.models import Cohort, CohortInvitation, Node, User
from backend.utils import cohort as ch
# Imported here, with the routes, also for its hook on a deleted
# invitation (first_reflection.remove_with_connection).
from backend.utils import first_reflection as fr
from backend.utils.timefmt import iso_utc

invitation_bp = Blueprint("cohort_invitation_bp", __name__)
cohort_bp = Blueprint("cohort_bp", __name__)
cohort_admin_bp = Blueprint("cohort_admin_bp", __name__)

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# Each part of a letter (opening, the part for the person, the private
# part) and the cohort's template.
MAX_LETTER_CHARS = 20_000
MAX_ABOUT_CHARS = 20_000
# The question the private reflection opens with.
MAX_FIRST_QUESTION_CHARS = 2_000
# The cohort's name (Admin's list shows it).
MAX_NAME_CHARS = 60
MAX_FOUNDER_NAME_CHARS = 64

LETTER_EMPTY = "The letter is empty. Write at least one of its parts."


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

def _open_paths(tip, root=None):
    """Where the existing pages open the reflection thread at *tip*: the
    thread page (Text) and Voice mode. A reply still being written is
    waited for. A finished reply of Loore's with nothing after it is
    played by Voice, with the record button beside it, so a person who
    comes back hears what they were last asked before they answer (Peter,
    2026-12-08): the first message (its speech made ahead,
    utils/first_reflection) and any later reply alike; Voice asks for the
    speech when it is missing. Voice goes on under *tip* afterwards. After
    something of the person's own, Voice opens at the record button."""
    if tip is None:
        return None
    pending = tip.node_type == "llm" and tip.llm_task_status in (
        "pending", "processing")
    if pending:
        return {"text": f"/node/{tip.id}?awaitLlm={tip.id}",
                "voice": f"/voice?resume={tip.id}&parent={tip.id}"}
    if tip.node_type == "llm" and tip.llm_task_status == "completed" \
            and not _is_gleaning(tip):
        return {"text": f"/node/{tip.id}",
                "voice": f"/voice?resume={tip.id}&parent={tip.id}"}
    return {"text": f"/node/{tip.id}", "voice": f"/voice?parent={tip.id}"}


def _is_gleaning(tip):
    """A glean's reply (a list of tweets and links) is never read aloud
    (#435): Voice opens at the record button under it."""
    from backend.utils.ca_feed import is_read_reply
    return is_read_reply(tip)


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
    open it. A thread made ahead (utils/first_reflection) counts only once
    the person has opened it from the letter: until then the cards say
    "Reflect", and their press opens it."""
    started_at = inv.reflection_started_at
    root = ch.reflection_root(inv, user_id) if started_at else None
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
        "open": _open_paths(tip, root),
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
            "founder": ch.founder_name(cohort),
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
    """The letter page. The first opening is kept as a time (not when the
    founder opens his own link), and each one in the reading record
    (utils/letter_tracking: when, the invitation's state, and whether the
    reader was signed out, the invited account or another; nothing else
    about the visitor, and nothing of the founder's). Once accepted the
    letter is no longer served here (the person reads it through
    /api/cohort/me)."""
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _no_store(_not_found()[0]), 404
    if inv.first_opened_at is None and not (
            current_user.is_authenticated
            and ch.is_founder_of(inv, current_user)):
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
        # Under a declined invitation: whether the page's delete button
        # deletes the account at once (cohort.may_delete_at_once: no email
        # address, nothing of the person's own) or through the account's
        # own deletion, with its days. The route asks again at the press.
        "delete_at_once": ch.may_delete_at_once(inv, user),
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
        return _declined_answer(inv)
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
    # The thread made ahead goes for good, unless it holds something of
    # theirs (Peter, 2026-12-07; utils/first_reflection.remove_thread).
    fr.prepare_quietly(inv, fr.remove_thread)
    return _declined_answer(inv)


def _declined_answer(inv):
    """The decline's answer, with what the page's delete button does (the
    thread made ahead is gone by now): ``delete_at_once`` as the GET's
    viewer has it."""
    return _no_store(jsonify({
        "state": "declined",
        "delete_at_once": ch.may_delete_at_once(
            inv, current_user._get_current_object())})), 200


DELETE_NOT_AT_ONCE = ("This account holds something of your own, so it is "
                      "deleted with days to undo it.")


@invitation_bp.route("/<code>/delete-account", methods=["POST"])
def delete_account_at_once(code):
    """The delete button under a declined invitation, for an account that
    holds nothing of the person's own (Peter, 2026-12-08: "the account
    should be deleted right away after the second delete button press").
    Body: {"confirm": "<username>"}, sent by the page after its warning
    that this cannot be undone; a JSON body, as the waiting list's POST,
    so that another site can't make a signed-in browser send it.

    Only the signed-in account, and only when the rule holds at this
    press (cohort.may_delete_at_once, asked again here, never taken from
    the page): the invitation is declined and the account's own, the
    account has no email address (an account with one confirms its
    deletion from an emailed link, as on the Account page) and it holds
    nothing of the person's own. Then the account's own deletion
    (routes/account_deletion.schedule_and_sign_out: the same refusals,
    the last admin among them, and the same end of the session), due now,
    and started at once (if that fails, the beat starts it within a
    minute). The account is hidden from this moment, so no session of it
    works while the purge runs, and nothing can restore it.

    401 signed out; 400 ``confirm_mismatch``; 409 ``cohort_not_declined``;
    403 ``cohort_not_yours``; 409 ``cohort_delete_not_at_once`` when the
    account has an email address or holds something of the person's own
    (the page then offers the Account page's deletion, POST
    /api/account/delete, with its days); a refusal of the deletion as the
    Account page answers it. 202 ``{"status": "deleting"}``."""
    from backend.routes.account_deletion import (
        _refused, schedule_and_sign_out)
    from backend.utils.account_deletion import AccountDeletionRefused
    from backend.utils import user_purge
    inv = ch.invitation_by_code(code)
    if inv is None:
        return _no_store(_not_found()[0]), 404
    if not current_user.is_authenticated:
        return _no_store(jsonify({"error": "Authentication required"})), 401
    if not request.is_json:
        return _no_store(jsonify({"error": "JSON body required"})), 400
    user = current_user._get_current_object()
    data = request.get_json(silent=True)
    typed = data.get("confirm") if isinstance(data, dict) else None
    if not isinstance(typed, str) or not typed.strip() or (
            typed.strip().lower() != (user.username or "").lower()):
        return _no_store(jsonify({"error": "Type your username to confirm.",
                                  "code": "confirm_mismatch"})), 400
    if inv.declined_at is None:
        return _no_store(jsonify({"error": "This invitation was not declined.",
                                  "code": "cohort_not_declined"})), 409
    if not ch.declined_by(inv, user):
        return _no_store(jsonify({"error": "This invitation is not yours.",
                                  "code": "cohort_not_yours"})), 403
    if not ch.may_delete_at_once(inv, user):
        return _no_store(jsonify({"error": DELETE_NOT_AT_ONCE,
                                  "code": "cohort_delete_not_at_once"})), 409
    user_id = user.id
    try:
        job = schedule_and_sign_out(user, at=_now())
    except AccountDeletionRefused as e:
        response, status = _refused(e)
        return _no_store(response), status
    current_app.logger.warning(
        "User %s deleted the account at once under declined invitation %s "
        "(job %s)", user_id, inv.id, job.id)
    try:
        from backend.tasks.user_purge import dispatch
        user_purge.start_job_now(job, dispatch)
    except Exception:  # noqa: BLE001 - the beat starts a due job
        current_app.logger.exception(
            "Deletion of user %s (job %s) not started at once; the beat "
            "starts it", user_id, job.id)
    return _no_store(jsonify({"status": "deleting"})), 202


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
    return jsonify({
        "invitation": _me_json(inv) if inv is not None else None,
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
        if bound:
            # The free period is the person's own since #849: offered now
            # with the cohort's length, started when they choose to, in the
            # dialog (utils/free_period).
            from backend.utils import free_period
            # An account prepared while payments were off is on "alpha":
            # it moves to "free" first, so the period applies (A.180).
            if ch.leave_alpha_if_prepared(
                    inv, current_user._get_current_object()):
                db.session.commit()
            days = ch.cohort_free_days(db.session.get(Cohort, inv.cohort_id))
            # Offered the uninvited sign-up's period and not started it:
            # the letter's takes its place.
            if free_period.take_over_for_invitation(
                    current_user._get_current_object(), days):
                db.session.commit()
            if free_period.offer(current_user._get_current_object(),
                                 free_period.SOURCE_COHORT, days):
                db.session.commit()
        _reconcile_free_ceiling([current_user.id])
        if bound:
            _letter_event(inv, "accepted")
            # The thread is made now when no account was there to make it
            # in at submit, its speech asked for at once (they are still
            # reading the private part).
            fr.prepare_on_accept(inv, current_user._get_current_object())
            # The founder's copies of the first message nothing needs now.
            fr.prepare_quietly(inv, fr.forget_on_accept)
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
    """Open the private reflection, the person's press of "Reflect by
    voice" or "Reflect in text" (Peter, 2026-12-07). The thread was made
    ahead in their account (utils/first_reflection: the prompt node of its
    own, without tools, and the first message as an AI reply with its
    speech): it opens with no model request and no speech request. Voice
    plays the first message at once (its speech is asked for then only
    when it is missing), Text shows it.

    Without the thread (no account when the invitation was submitted and
    none made at acceptance, or the person deleted it), it is made now
    from the stored first message; without a stored first message, the
    person's own model writes it now (first_reflection.run_opening), and
    the pages wait for it. A thread that ends in an AI reply that failed
    gets it asked for again under the same parent: the letter page's
    "Try again". The first press marks the reflection begun."""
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
    # Before the free period starts, Voice is open in the first reflection
    # (#849: User.has_voice_mode).
    if mode == "voice" and not user.has_voice_mode:
        return jsonify({"error": "Voice mode is not available on this "
                                 "account. Choose text.",
                        "code": "voice_unavailable"}), 403

    first_press = inv.reflection_started_at is None

    def opened(root, tip, how, status=200, **extra):
        """The thread is open at *tip*: the reflection begins (once) and
        the reading record says which card did it, and how."""
        if inv.reflection_started_at is None:
            inv.reflection_started_at = _now()
        db.session.commit()
        _letter_event(inv, "reflection_start", {"mode": mode, "how": how})
        # The reply holding the first message, when the thread opens at it.
        at_opening = (tip is not None and tip.node_type == "llm"
                      and tip.parent_id == root.id)
        if at_opening and fr.audio_stalled(tip):
            # Its speech was lost on the way (a task that died): asked for
            # again now, so Voice does not wait for a run that never ends.
            # The text shows whatever happens to the speech.
            fr.request_audio(tip, user.id, again=True)
        body = {"created": first_press, "reflection_node_id": root.id,
                "opening_node_id": tip.id if at_opening else None,
                "task_id": None, "mode": mode,
                "open": _open_paths(tip, root)}
        body.update(extra)
        return jsonify(body), status

    root = ch.reflection_root(inv, user.id)
    tip = None
    if root is not None:
        tip_id, _ = ch.thread_path(root.id, user.id)
        tip = db.session.get(Node, tip_id) if tip_id else None

    # A thread that ends in a reply that will not come: asked for again
    # under the same parent. The first message (directly under the
    # prompt) is written again by the drafting request; any later reply
    # by the thread's own reply task.
    retry_parent = None
    if _failed_reply(tip):
        retry_parent = (db.session.get(Node, tip.parent_id)
                        if tip.parent_id else None)
        if retry_parent is None or retry_parent.deleted_at is not None:
            retry_parent = root
    elif tip is not None:
        # The thread is there, the first message made ahead or more: it
        # opens as it is.
        return opened(root, tip, "new" if first_press else "going")

    if retry_parent is None:
        # Nothing to open yet: the first message stored on the invitation
        # becomes the thread now, without any request.
        text = inv.get_first_message().strip()
        if text:
            reply = None
            if root is None:
                reply = fr.build_thread(inv, user=user, speak=False)
                if reply is not None:
                    root = db.session.get(Node, inv.reflection_node_id)
                else:
                    # What is left of an earlier thread is theirs: a new one.
                    root = fr.make_root(inv, user)
            if reply is None:
                reply = fr.make_reply(inv, root, user, text)
                db.session.commit()
            return opened(root, reply, "new" if first_press else "going")
        if root is None:
            root = fr.make_root(inv, user)
            db.session.flush()
        retry_parent = root
        how = "new" if first_press else "going"
    else:
        how = "retry"

    # A reply is asked for: the first message by the person's own model
    # (no first message stored, or it failed), or a later reply again.
    opening = retry_parent.id == root.id
    ai_usage = user.default_ai_usage
    model_id = pick_model_for_generation(
        None if opening else retry_parent, user)
    try:
        llm_node, task_id = create_llm_placeholder(
            retry_parent.id, model_id, user.id, ai_usage=ai_usage,
            enqueue=not opening,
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
        # The thread is kept, the reply skipped, as Text mode does.
        resp, status = opened(root, None, how, 202, llm_error=str(e))
        return resp, status
    except (ThreadTooLong, TooManyReplies) as e:
        resp, status = opened(root, None, how, 202,
                              **reply_skipped_fields(e))
        return resp, status
    if opening:
        fr.dispatch_opening(inv, llm_node)
    return opened(root, llm_node, how, 202, opening_node_id=llm_node.id,
                  task_id=task_id)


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


def _signed_in_times(invitation_ids):
    """{invitation id: the first time its invited reader came back from
    X} (the reading record's ``signed_in``). Times only."""
    if not invitation_ids:
        return {}
    from backend.models import LetterEvent
    rows = db.session.query(
        LetterEvent.invitation_id, db.func.min(LetterEvent.at)).filter(
        LetterEvent.invitation_id.in_(list(invitation_ids)),
        LetterEvent.kind == "signed_in",
        LetterEvent.reader == "invited").group_by(
        LetterEvent.invitation_id).all()
    return {iid: at for iid, at in rows}


def _funnel(invitations, users, signed_in):
    """The founder's funnel (#849): how many letters were opened, how many
    of their people signed in, started the first reflection, reached its
    limit before the free period (Loore's reply closed it), and started
    the free period. Counts only, from times on the rows."""
    funnel = {"invitations": len(invitations), "opened": 0,
              "signed_in": 0, "reflection_started": 0,
              "reflection_finished": 0, "free_period_started": 0}
    for inv in invitations:
        user = users.get(inv.user_id)
        if inv.first_opened_at:
            funnel["opened"] += 1
        if signed_in.get(inv.id) or inv.claimed_at:
            funnel["signed_in"] += 1
        if inv.reflection_started_at:
            funnel["reflection_started"] += 1
        if inv.reflection_limit_at:
            funnel["reflection_finished"] += 1
        if user is not None and user.free_period_started_at is not None \
                and user.free_period_source:
            funnel["free_period_started"] += 1
    return funnel


def _admin_cohort_json(cohort):
    counts = {}
    invitations = CohortInvitation.query.filter_by(cohort_id=cohort.id).all()
    for inv in invitations:
        state = ch.invitation_state(inv)
        counts[state] = counts.get(state, 0) + 1
    user_ids = {i.user_id for i in invitations if i.user_id}
    users = ({u.id: u for u in User.query.filter(User.id.in_(user_ids))}
             if user_ids else {})
    return {
        "id": cohort.id,
        "name": cohort.name,
        # The letter template: the opening of every new invitation.
        "about": cohort.about,
        "founder_name": cohort.founder_name,
        "founder": ch.founder_name(cohort),
        # The free period's length in days (#849): each person's starts
        # when they start it.
        "free_days": ch.cohort_free_days(cohort),
        # The date of the invitations accepted before #849, which keep it.
        "free_until": (cohort.free_until.isoformat()
                       if cohort.free_until else None),
        "created_at": iso_utc(cohort.created_at),
        "state_counts": counts,
        "funnel": _funnel(invitations, users,
                          _signed_in_times([i.id for i in invitations])),
    }


_TIMESTAMPS = ("created_at", "first_opened_at", "claimed_at",
               "reflection_started_at", "reflection_limit_at",
               "declined_at", "closed_at")


def _free_period_json(inv, user, cohort):
    """The person's free period, for the founder's row (#849): "by_date"
    for an invitation accepted before #849 (its cohort's Free until),
    else "not_started" / "running" / "ended" with its start and end;
    null before acceptance. Times only."""
    if user is None or not ch.is_claimed(inv):
        return None
    if not user.free_period_source:
        until = cohort.free_until if cohort else None
        return {"state": "by_date",
                "until": until.isoformat() if until else None}
    started = user.free_period_started_at
    ends = user.free_period_ends_at
    if started is None:
        state = "not_started"
    elif ends is not None and datetime.utcnow() < ends:
        state = "running"
    else:
        state = "ended"
    return {"state": state, "days": user.free_period_days,
            "started_at": iso_utc(started), "ends_at": iso_utc(ends)}


def _admin_invitation_json(inv, cohort=None, signed_in=None):
    """States, timestamps and the founder's own letter in its four parts
    (he wrote them; these routes are his alone). No node id, no node
    text, nothing the person wrote."""
    user = db.session.get(User, inv.user_id) if inv.user_id else None
    if cohort is None:
        cohort = db.session.get(Cohort, inv.cohort_id)
    claimed = ch.is_claimed(inv)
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
        # The first message of the reflection and whether its speech is
        # ready ("ready", "making", "missing"; null without the thread made
        # ahead), until the invitation is accepted. Afterwards nothing that
        # concerns the thread: it is theirs.
        "first_message": (None if claimed
                          else inv.get_first_message() or None),
        "first_message_audio": None if claimed else fr.audio_state(inv),
        # The person's free period (#849): not started / started on /
        # ends on.
        "free_period": _free_period_json(inv, user, cohort),
    }
    for name in _TIMESTAMPS:
        out[name] = iso_utc(getattr(inv, name))
    if signed_in is None:
        signed_in = _signed_in_times([inv.id])
    # The first time the invited person came back from X with the link.
    out["signed_in_at"] = iso_utc(signed_in.get(inv.id))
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


def _days(data, key):
    """A free period's length: whole days, 1 to free_period.MAX_DAYS;
    absent or empty: the trial's days."""
    from backend.utils.free_period import MAX_DAYS, default_days
    value = data.get(key)
    if value in (None, ""):
        return default_days()
    if isinstance(value, bool):
        raise _BadField(f"{key} must be a number of days.")
    try:
        days = int(value)
    except (TypeError, ValueError):
        raise _BadField(f"{key} must be a number of days.")
    if str(days) != str(value).strip() or not 1 <= days <= MAX_DAYS:
        raise _BadField(f"{key} must be whole days, 1 to {MAX_DAYS}.")
    return days


# free_until stays for the invitations accepted before #849 (D7); the
# founder's form sends free_days.
_COHORT_FIELDS = ("name", "about", "founder_name", "free_until", "free_days")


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
        elif key == "free_days":
            cohort.free_days = _days(data, key)


@cohort_admin_bp.route("", methods=["GET"])
def admin_list_cohorts():
    from backend.utils.free_period import default_days
    return jsonify({"cohorts": [_admin_cohort_json(c) for c in
                                ch.owned_cohorts(current_user.id)],
                    # The free period's length by default: the trial's
                    # (Peter, 2026-11-30; #849: a length, per person).
                    "free_days": default_days()}), 200


@cohort_admin_bp.route("", methods=["POST"])
def admin_create_cohort():
    data = request.get_json(silent=True) or {}
    cohort = Cohort(owner_user_id=current_user.id)
    try:
        _apply_cohort_fields(cohort, data, creating=True)
    except _BadField as e:
        return jsonify({"error": str(e)}), 400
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
    old_free_days = cohort.free_days
    try:
        _apply_cohort_fields(cohort, data)
    except _BadField as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    db.session.commit()
    live_users = [uid for (uid,) in db.session.query(
        CohortInvitation.user_id).filter(
        CohortInvitation.cohort_id == cohort.id,
        CohortInvitation.user_id.isnot(None),
        CohortInvitation.declined_at.is_(None),
        CohortInvitation.closed_at.is_(None))]
    if cohort.free_days != old_free_days:
        # A new length reaches the people who have not started theirs; a
        # period running keeps the length it started with.
        from backend.utils.free_period import set_days_before_start
        set_days_before_start(live_users, ch.cohort_free_days(cohort))
        db.session.commit()
    if cohort.free_until != old_free_until:
        # The free period's ceiling follows its dates at once.
        _reconcile_free_ceiling(live_users)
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
    signed_in = _signed_in_times([i.id for i in rows])
    return jsonify({"invitations": [
        _admin_invitation_json(i, cohort, signed_in) for i in rows],
        "came_through": came}), 200


def _letter_parts(data, partial=False):
    """The letter's parts in *data*: {field: text or None}, only the
    fields present when *partial*. Raises _BadField."""
    from backend.utils.first_reflection import MAX_FIRST_MESSAGE_CHARS
    limits = {"opening": MAX_LETTER_CHARS, "letter": MAX_LETTER_CHARS,
              "letter_private": MAX_LETTER_CHARS,
              "first_question": MAX_FIRST_QUESTION_CHARS,
              "first_message": MAX_FIRST_MESSAGE_CHARS}
    return {key: _text(data, key, limit) for key, limit in limits.items()
            if not partial or key in data}


_SETTERS = {"opening": "set_opening", "letter": "set_letter",
            "letter_private": "set_letter_private",
            "first_question": "set_first_question",
            "first_message": "set_first_message"}


# Every invitation carries the first message of the person's reflection
# (Peter, 2026-12-08): it and its speech are made ahead, so nobody waits
# for a model at the press.
FIRST_MESSAGE_REQUIRED = ("An invitation needs the first message of the "
                          "person's reflection.")
# ... and the question the reflection asks (Peter, 2026-12-08).
QUESTION_REQUIRED = ("An invitation needs the question for the person's "
                     "reflection.")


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
    return create_invitation(cohort, request.get_json(silent=True) or {},
                             payer_id=current_user.id)


def create_invitation(cohort, data, payer_id):
    """The invitation the founder's form makes (admin_create_invitation),
    also made by the letter screen's Submit (routes/letter_drafts): the
    same checks and the same answer, ``(response, status)``. Raises
    CohortError for the whitelist's refusals."""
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
    if not (inv.get_first_question() or "").strip():
        return jsonify({"error": QUESTION_REQUIRED,
                        "code": "cohort_question_required"}), 400
    if not inv.get_first_message().strip():
        return jsonify({"error": FIRST_MESSAGE_REQUIRED,
                        "code": "cohort_first_message_required"}), 400
    if handle:
        if CohortInvitation.query.filter_by(
                cohort_id=cohort.id, x_handle=handle).first() is not None:
            return jsonify({"error": f"There is already an invitation for "
                                     f"@{handle} in this cohort."}), 409
        _user, inv.x_id, inv.account_prepared = ch.prepare_invited_account(
            handle, x_lookup=data.get("x_lookup") is True,
            payer_id=payer_id)
    db.session.add(inv)
    db.session.commit()
    # The reflection's thread, made now in the person's account with the
    # first message and its speech (utils/first_reflection); without an
    # account yet, at acceptance.
    fr.prepare_quietly(inv, fr.build_thread)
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
    # What the thread made ahead is made from (the prompt holds the letter
    # written for the person and the question; the reply, the first
    # message).
    before = (ch.personal_letter(inv), inv.get_first_message().strip(),
              (inv.get_first_question() or "").strip())
    for key, value in parts.items():
        getattr(inv, _SETTERS[key])(value)
    if _letter_is_empty(inv, cohort):
        db.session.rollback()
        return jsonify({"error": LETTER_EMPTY}), 400
    if not (inv.get_first_question() or "").strip():
        db.session.rollback()
        return jsonify({"error": QUESTION_REQUIRED,
                        "code": "cohort_question_required"}), 400
    if not inv.get_first_message().strip():
        db.session.rollback()
        return jsonify({"error": FIRST_MESSAGE_REQUIRED,
                        "code": "cohort_first_message_required"}), 400
    db.session.commit()
    after = (ch.personal_letter(inv), inv.get_first_message().strip(),
             (inv.get_first_question() or "").strip())
    if after != before or (after[1] and fr.reply_of(inv) is None):
        # Made again, text and speech (unless it holds something of the
        # person's); an emptied first message removes it.
        fr.prepare_quietly(inv, fr.rebuild_thread)
    return jsonify({"invitation": _admin_invitation_json(inv, cohort)}), 200


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/reopen",
    methods=["POST"])
@_error_answers
def admin_reopen(cohort_id, invitation_id):
    """Undo a "Not for me" (a click by mistake). Given before anyone
    accepted the invitation: the link shows the letter again. Given by the
    account that had accepted it: the invitation is accepted again by that
    same account, as it was, its free period too (its ceiling still
    counts from the first acceptance). Not for a closed invitation, nor
    when the account that accepted it is gone or being deleted, or has
    accepted another invitation since. Loore tells nobody."""
    cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    refused = jsonify({"error": "This invitation can't be reopened.",
                       "code": "cohort_not_reopenable"}), 409
    if inv.declined_at is None or inv.closed_at is not None:
        return refused
    if ch.is_claimed(inv):
        user = db.session.get(User, inv.user_id) if inv.user_id else None
        other = ch.invitation_for_user(user.id) if user else None
        if user is None or user.deleted_at is not None or (
                other is not None and other.id != inv.id
                and ch.is_live(other)):
            return refused
    inv.declined_at = None
    db.session.commit()
    if inv.user_id is not None:
        # The free period's ceiling applies again at once.
        _reconcile_free_ceiling([inv.user_id])
    # The thread "Not for me" removed is made again (utils/first_reflection).
    fr.prepare_quietly(inv, fr.build_thread)
    # The reading record: when the Not for me was undone (the founder's).
    _letter_event(inv, "reopened")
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
    if not ch.is_claimed(inv):
        # Before acceptance the thread made ahead goes for good (after it,
        # the thread is theirs and stays).
        fr.prepare_quietly(inv, fr.remove_thread)
    return jsonify({"invitation": _admin_invitation_json(inv, cohort)}), 200


# ── The reflection's first message (the founder) ────────────────────────
#
# utils/first_reflection.py. "Draft it" asks the invited person's own
# model for the first message in the background; the founder's page asks
# for the request until it has ended and puts its text into the field he
# edits (the letter screen's draft keeps it itself). Saving the field on
# the invitation makes the thread in the person's account again.

@cohort_admin_bp.route("/<int:cohort_id>/first-message", methods=["POST"])
@_error_answers
def admin_draft_first_message(cohort_id):
    """"Draft it": {invitation_id | letter_draft_id | x_handle, letter?,
    letter_private?, first_question?}. The letter and the question are the
    form's as they stand (else the invitation's, or the letter screen's
    draft as saved). 202 {job}. Refused (409) for an account someone uses,
    one set to No AI, one at its spending limit, one whose provider has no
    model or key here, an accepted invitation, and without an account."""
    from backend.models import LetterDraft
    from backend.utils import letter_drafts as ld
    cohort = _owned_cohort_or_404(cohort_id)
    data = request.get_json(silent=True) or {}
    try:
        given = _letter_parts(data, partial=True)
    except _BadField as e:
        return jsonify({"error": str(e)}), 400
    invitation_id = letter_draft_id = None
    if data.get("invitation_id") is not None:
        _c, inv = _owned_invitation_or_404(cohort_id,
                                           _int(data["invitation_id"]))
        if not ch.is_live(inv):
            return jsonify({"error": ch.NOT_OPEN,
                            "code": "cohort_not_open"}), 409
        if ch.is_claimed(inv):
            return jsonify({"error": fr.NOT_EDITABLE,
                            "code": "cohort_claimed"}), 409
        invitation_id = inv.id
        user = fr.account_for(inv)
        base = {"letter": inv.get_letter(),
                "letter_private": inv.get_letter_private(),
                "first_question": inv.get_first_question()}
    elif data.get("letter_draft_id") is not None:
        draft = db.session.get(LetterDraft, _int(data["letter_draft_id"]))
        if draft is None or draft.cohort_id != cohort.id:
            raise ch.CohortError(ch.NOT_FOUND, 404)
        if draft.invitation_id:
            return jsonify({"error": ld.SUBMITTED,
                            "code": "letter_submitted"}), 409
        letter_draft_id = draft.id
        user = ld.account_of(draft)
        body = ld.invitation_body(draft)
        base = {k: body[k] for k in ("letter", "letter_private",
                                     "first_question")}
    else:
        user = fr.account_for_handle(data.get("x_handle"))
        base = {"letter": "", "letter_private": "", "first_question": ""}
    for key in ("letter", "letter_private", "first_question"):
        if key in given:
            base[key] = given[key] or ""
    mat = fr.material(cohort, base["letter"], base["letter_private"],
                      base["first_question"])
    try:
        job = fr.start_job(cohort, user, mat, invitation_id=invitation_id,
                           letter_draft_id=letter_draft_id)
    except fr.FirstMessageError as e:
        db.session.rollback()
        return jsonify({"error": e.message, "code": e.code}), e.status
    return jsonify({"job": fr.job_json(job)}), 202


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ch.CohortError(ch.NOT_FOUND, 404)


@cohort_admin_bp.route("/<int:cohort_id>/first-message/<int:job_id>",
                       methods=["GET"])
@_error_answers
def admin_first_message_job(cohort_id, job_id):
    """{job}: one "Draft it" request of this cohort's, with its text once
    it has ended."""
    from backend.models import FirstMessageDraft
    cohort = _owned_cohort_or_404(cohort_id)
    job = db.session.get(FirstMessageDraft, job_id)
    if job is None or job.cohort_id != cohort.id:
        raise ch.CohortError(ch.NOT_FOUND, 404)
    return jsonify({"job": fr.job_json(job)}), 200


@cohort_admin_bp.route(
    "/<int:cohort_id>/invitations/<int:invitation_id>/first-message/audio",
    methods=["POST"])
@_error_answers
def admin_first_message_audio(cohort_id, invitation_id):
    """"Make the audio again": the speech of the first message made ahead,
    asked for again (at the person's account's cost), when it is missing.
    Until the invitation is accepted."""
    cohort, inv = _owned_invitation_or_404(cohort_id, invitation_id)
    if not ch.is_live(inv):
        return jsonify({"error": ch.NOT_OPEN, "code": "cohort_not_open"}), 409
    if ch.is_claimed(inv):
        return jsonify({"error": fr.NOT_EDITABLE,
                        "code": "cohort_claimed"}), 409
    reply = fr.reply_of(inv)
    if reply is None:
        reply = fr.prepare_quietly(inv, fr.build_thread)
    else:
        user = fr.account_for(inv)
        fr.request_audio(reply, user.id if user else reply.human_owner_id,
                         again=True)
    return jsonify({"invitation": _admin_invitation_json(inv, cohort)}), 200
