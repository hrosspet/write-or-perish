"""The dev-update channel (#207): user-facing changelog, targeted
notifications, and admin polls, served through one surface with shared
read/skip semantics. Skip = show again on next open; read = gone for good.

Everything here is per-user private state. Poll answers cross the privacy
boundary ONLY through the explicit /send endpoint (opt-in 2) — see
PollResponse in models.py.
"""
import logging
from datetime import datetime

from flask import Blueprint, jsonify, request, current_app, abort
from flask_login import login_required, current_user

from backend.extensions import db
from backend.models import (
    ChangelogReadState, UserNotification, Poll, PollResponse,
)
from backend.utils.changelog import parse_changelog, unread_sections_for
from backend.utils.errands import NOTIFICATION as ERRAND, notice_link
from backend.utils.own_entries import has_own_entries
from backend.utils.profile_versions import current_profile_version
from backend.utils.timefmt import iso_utc

logger = logging.getLogger(__name__)

updates_bp = Blueprint("updates_bp", __name__)

CIRCLE_NOTE_TYPE = "circle_share"
# The newest unread notifications served, and as many newest notes about
# shared entries (Circles), each list on its own: the notes about entries
# shared with the user never take the place of their other notifications.
UNREAD_SHOWN = 20

# Drafts one answer may ask for. The web and iPhone apps offer "Draft with
# AI" once per answer, and again only after a draft that did not work
# (draft_failed), so a real answer asks for one or two; five leaves room
# for a few failures in a row. Writing the answer by hand stays possible
# past it. Each draft is a billed model call on the polls system account.
MAX_DRAFTS_PER_ANSWER = 5
TOO_MANY_DRAFTS_TEXT = ("This answer has had as many AI drafts as Loore "
                        "offers. You can still write your own answer.")
DRAFT_IN_PROGRESS_TEXT = "Draft still generating."


def _updates_enabled():
    return current_app.config.get("DEV_UPDATES_V1", True)


def _model_display_name(model_id):
    """The name the apps show for *model_id* (SUPPORTED_MODELS'
    display_name, else the id itself), or None without one."""
    if not model_id:
        return None
    model_cfg = current_app.config["SUPPORTED_MODELS"].get(model_id) or {}
    return model_cfg.get("display_name", model_id)


def _serialize_response(resp):
    """The user's own view of their poll response (drafts included —
    they're private to the user). ``generated_by_name``: the model that
    wrote the draft in the form, by the name the apps show; the "Drafted
    by" line names it (the first-visit stories, 2026-12-14), not the model
    a new draft would use now."""
    if resp is None:
        return None
    return {
        "status": resp.status,
        "content": resp.get_content(),
        "generated_by": resp.generated_by,
        "generated_by_name": _model_display_name(resp.generated_by),
        "draft_requested_at": iso_utc(resp.draft_requested_at),
        "sent_at": iso_utc(resp.sent_at),
    }


def _poll_draft_terms(poll, user):
    """What the user is consenting to in opt-in 1 — shown BEFORE they
    ask for a draft. The model is the one that would draft for this user
    (llm_nodes.poll_draft_model: the poll's model on the user's own
    provider, else the user's own model); None when no draft would be
    made for them (the apps then say "the AI", and a draft asked for ends
    as 'draft_failed')."""
    from backend.utils.llm_nodes import poll_draft_model
    model_id = poll_draft_model(poll.model_id, user)
    return {
        "model": _model_display_name(model_id),
        "data_source": poll.data_source,
    }


def _profile_meta(user):
    """Which edition the "Profile updated" notification is announcing, and
    when it was generated.

    Skip keeps a notification unread, so this one can sit in the modal for
    weeks after the generation it announces. Without a stamp it reads as
    brand new every visit — users have reported exactly that. Renders as
    the item's date line, same wording as the profile page ("v7 · Aug 9").
    """
    version, created_at = current_profile_version(user.id)
    if version is None:
        return None
    return {"version": version, "created_at": iso_utc(created_at)}


def _open_circle_note_rows():
    """The user's newest unread notes about shared entries whose entry is
    open to them now (CircleSets.readable), at most UNREAD_SHOWN. A note
    whose entry is closed is not read here, so it never takes the place
    of a note that can be shown; it stays unread and shows again if the
    entry opens again. None while Circles is off for the user."""
    from backend.utils.circles import circles_enabled
    from backend.utils.privacy import readable_entry_ids
    if not circles_enabled(current_user):
        return []
    readable = readable_entry_ids(current_user.id)
    if not readable:
        return []
    return UserNotification.query.filter(
        UserNotification.user_id == current_user.id,
        UserNotification.status == "unread",
        UserNotification.type == CIRCLE_NOTE_TYPE,
        UserNotification.node_id.in_(readable),
    ).order_by(UserNotification.created_at.desc()).limit(UNREAD_SHOWN).all()


def _circle_notes(rows):
    """The notes about shared entries (Circles), each with the name of
    the person who shared and the entry's id for the note's two actions.
    A note is shown only while the entry is open to the user: one whose
    entry was taken back or deleted, whose author removed or was hidden
    by the user, or that arrives while Circles is off, is left out (it
    stays unread, and shows again if the entry opens again)."""
    from backend.models import Node, User
    from backend.utils.circles import circles_enabled
    from backend.utils.privacy import can_user_access_node
    if not rows or not circles_enabled(current_user):
        return []
    out = []
    for n in rows:
        node = db.session.get(Node, n.node_id) if n.node_id else None
        actor = db.session.get(User, n.actor_user_id) \
            if n.actor_user_id else None
        if (node is None or actor is None
                or not can_user_access_node(node, current_user.id)):
            continue
        out.append({
            "id": n.id,
            "type": n.type,
            "title": f"@{actor.username} shared an entry with you.",
            "body": n.body,
            "link": n.link,
            "created_at": iso_utc(n.created_at),
            "meta": None,
            "node_id": node.id,
            "actor_username": actor.username,
        })
    return out


def _pending_polls_for(user):
    """Active polls the user hasn't resolved (sent or declined).

    None until the user has written an entry in Loore (#392). Before
    that the question means little, and "Draft with AI" has nothing of
    theirs to draw on. Imports don't count: the same condition as the
    welcome question (#391)."""
    if not has_own_entries(user.id):
        return []
    responses = {
        r.poll_id: r
        for r in PollResponse.query.filter_by(user_id=user.id).all()
    }
    pending = []
    for poll in Poll.query.filter_by(closed_at=None).order_by(
            Poll.created_at.asc()).all():
        if not poll.reaches(user.id):
            continue
        resp = responses.get(poll.id)
        if resp is not None and resp.status in ("sent", "declined"):
            continue
        pending.append({
            "id": poll.id,
            "question": poll.question,
            "created_at": iso_utc(poll.created_at),
            "draft_terms": _poll_draft_terms(poll, user),
            "response": _serialize_response(resp),
        })
    return pending


@updates_bp.route("", methods=["GET"])
@login_required
def get_updates():
    """Everything unread for the current user. All lists empty -> the
    frontend shows nothing."""
    if not _updates_enabled():
        return jsonify(
            {"changelog": [], "notifications": [], "polls": []}), 200

    read_states = ChangelogReadState.query.filter_by(
        user_id=current_user.id).all()
    changelog = [
        {
            "id": s["id"],
            "title": s["title"],
            "date": s["date"].isoformat() if s["date"] else None,
            "body": s["body"],
        }
        for s in unread_sections_for(current_user, read_states)
    ]

    # Before the terms are accepted (A.226) the apps show unread changelog
    # sections first, so an announcement that explains new terms comes
    # before them. Notifications and polls wait for the terms: a poll's
    # "Draft with AI" would be a model call.
    from backend.routes.dashboard import _terms_up_to_date
    if not _terms_up_to_date(current_user):
        return jsonify({
            "changelog": changelog, "notifications": [], "polls": [],
        }), 200

    from backend.utils.introduction_requests import notices
    # What the person asked for (FIX_REQUESTS_V1): what is live now.
    from backend.utils import fix_requests
    from backend.utils.client_platform import request_client
    fix_requests.visit(current_user)
    client = request_client()

    unread = UserNotification.query.filter(
        UserNotification.user_id == current_user.id,
        UserNotification.status == "unread",
        UserNotification.type != CIRCLE_NOTE_TYPE,
    ).order_by(UserNotification.created_at.desc()).limit(
        UNREAD_SHOWN).all()
    # One lookup for the whole batch, and only when it's needed — the
    # notification's own created_at can't carry it (notify_user updates an
    # unread row in place and leaves created_at at the first announcement).
    profile_meta = (
        _profile_meta(current_user)
        if any(n.type == "profile_ready" for n in unread)
        else None
    )
    # An introduction's notice says what is so now, or nothing more
    # (introduction_requests.notices).
    said = notices(current_user, unread)
    notifications = [
        {
            "id": n.id,
            "type": n.type,
            "title": n.title,
            **dict(zip(("body", "link"),
                       fix_requests.for_client(n, client))),
            # An errand's page isn't there while errands are off for them.
            **({"link": notice_link(n, current_user)}
               if n.type == ERRAND else {}),
            "created_at": iso_utc(n.created_at),
            "meta": profile_meta if n.type == "profile_ready" else None,
            **(said.get(n.id) or {}),
        }
        for n in unread if said.get(n.id, True)
    ]
    notifications.extend(_circle_notes(_open_circle_note_rows()))
    notifications.sort(key=lambda n: n["created_at"] or "", reverse=True)

    return jsonify({
        "changelog": changelog,
        "notifications": notifications,
        "polls": _pending_polls_for(current_user),
    }), 200


# ---------------------------------------------------------------------------
# Changelog read/skip
# ---------------------------------------------------------------------------

@updates_bp.route("/changelog/<section_id>/<action>", methods=["POST"])
@login_required
def mark_changelog(section_id, action):
    if action not in ("read", "skip"):
        return jsonify({"error": "Unknown action"}), 404
    if not any(s["id"] == section_id for s in parse_changelog()):
        return jsonify({"error": "Unknown section"}), 404

    state = ChangelogReadState.query.filter_by(
        user_id=current_user.id, section_id=section_id).first()
    if state is None:
        state = ChangelogReadState(
            user_id=current_user.id, section_id=section_id)
        db.session.add(state)
    state.status = "read" if action == "read" else "skipped"
    db.session.commit()
    return jsonify({"section_id": section_id, "status": state.status}), 200


# ---------------------------------------------------------------------------
# Notifications read/skip
# ---------------------------------------------------------------------------

@updates_bp.route("/notifications/<int:notification_id>/<action>",
                  methods=["POST"])
@login_required
def mark_notification(notification_id, action):
    if action not in ("read", "skip"):
        return jsonify({"error": "Unknown action"}), 404
    notification = UserNotification.query.filter_by(
        id=notification_id, user_id=current_user.id).first_or_404()
    if action == "read":
        notification.status = "read"
        notification.read_at = datetime.utcnow()
    else:
        notification.skipped_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"id": notification.id, "status": notification.status}), 200


# ---------------------------------------------------------------------------
# Polls — the user side (two-phase opt-in)
# ---------------------------------------------------------------------------

def _get_poll_for_user(poll_id):
    """The poll, or 404 when it is not addressed to the current user (a
    one-user poll is invisible to everyone else, #411)."""
    poll = Poll.query.get_or_404(poll_id)
    if not poll.reaches(current_user.id):
        abort(404)
    return poll


def _get_active_poll(poll_id):
    poll = _get_poll_for_user(poll_id)
    if poll.closed_at is not None:
        return None
    return poll


def _get_or_create_response(poll):
    # An answer "Delete all my content" hid is replaced by the new one
    # (#268): the poll's unique key would refuse a second row.
    from backend.utils.hidden_rows import drop_hidden_poll_response
    drop_hidden_poll_response(poll.id, current_user.id)
    resp = PollResponse.query.filter_by(
        poll_id=poll.id, user_id=current_user.id).first()
    if resp is None:
        resp = PollResponse(poll_id=poll.id, user_id=current_user.id)
        db.session.add(resp)
    return resp


@updates_bp.route("/polls/<int:poll_id>", methods=["GET"])
@login_required
def get_poll(poll_id):
    """Poll + the user's own response state (polled while a draft is being
    generated)."""
    poll = _get_poll_for_user(poll_id)
    resp = PollResponse.query.filter_by(
        poll_id=poll.id, user_id=current_user.id).first()
    return jsonify({
        "id": poll.id,
        "question": poll.question,
        "active": poll.active,
        "draft_terms": _poll_draft_terms(poll, current_user),
        "response": _serialize_response(resp),
    }), 200


@updates_bp.route("/polls/<int:poll_id>/draft", methods=["POST"])
@login_required
def request_draft(poll_id):
    """Opt-in 1: the user asks the LLM to draft an answer from their
    archive. Refused when their global AI-usage setting opts out. No
    spend-cap check: draft costs land on the polls system account, not
    the user (they're answering OUR question). One draft at a time, and
    at most MAX_DRAFTS_PER_ANSWER per answer (then 429
    ``too_many_drafts``; the answer can still be written by hand)."""
    from backend.utils.privacy import AI_ALLOWED
    # Payments on (#438): a draft is a billed model call, so none without
    # the paid set. Writing an answer by hand stays.
    from backend.utils.subscriptions import refuse_billed_call
    refused = refuse_billed_call(current_user, "ai")
    if refused is not None:
        return refused

    poll = _get_active_poll(poll_id)
    if poll is None:
        return jsonify({"error": "This poll is closed."}), 409
    if current_user.default_ai_usage not in AI_ALLOWED:
        return jsonify({
            "error": "Your AI-usage setting doesn't allow this. You can "
                     "still write an answer yourself."}), 403

    resp = _get_or_create_response(poll)
    if resp.id is None:
        db.session.flush()
    # The move into 'drafting' is one conditional UPDATE: of two requests
    # at once only one matches, and only that one queues a draft. It also
    # counts the draft against MAX_DRAFTS_PER_ANSWER.
    claimed = PollResponse.query.filter(
        PollResponse.id == resp.id,
        PollResponse.status.notin_(("drafting", "sent")),
        PollResponse.draft_count < MAX_DRAFTS_PER_ANSWER,
    ).update({
        PollResponse.status: "drafting",
        PollResponse.draft_requested_at: datetime.utcnow(),
        PollResponse.draft_count: PollResponse.draft_count + 1,
    }, synchronize_session=False)
    db.session.commit()
    if not claimed:
        db.session.refresh(resp)
        if resp.status == "sent":
            return jsonify({"error": "Already sent."}), 409
        if resp.status == "drafting":
            return jsonify({"response": _serialize_response(resp)}), 200
        return jsonify({"error": TOO_MANY_DRAFTS_TEXT,
                        "code": "too_many_drafts"}), 429

    from backend.tasks.poll_draft import submit_poll_draft
    try:
        submit_poll_draft.delay(resp.id)
    except Exception:
        # Nothing was queued: the answer leaves 'drafting' as a draft that
        # did not work (the person can write it or ask again), and the
        # request is not counted.
        db.session.rollback()
        PollResponse.query.filter(
            PollResponse.id == resp.id,
            PollResponse.status == "drafting",
        ).update({
            PollResponse.status: "draft_failed",
            PollResponse.draft_count: PollResponse.draft_count - 1,
        }, synchronize_session=False)
        db.session.commit()
        raise
    return jsonify({"response": _serialize_response(resp)}), 202


@updates_bp.route("/polls/<int:poll_id>/response", methods=["PUT"])
@login_required
def save_response(poll_id):
    """Save a hand-written or edited answer (still private)."""
    poll = _get_active_poll(poll_id)
    if poll is None:
        return jsonify({"error": "This poll is closed."}), 409
    content = (request.get_json() or {}).get("content", "")
    if not content.strip():
        return jsonify({"error": "Answer is empty."}), 400

    resp = _get_or_create_response(poll)
    if resp.id is not None:
        # Read again with the row locked to the commit (PostgreSQL), so a
        # draft request at the same moment either comes first (and this is
        # refused below) or after this answer is saved.
        resp = PollResponse.query.filter_by(id=resp.id).with_for_update() \
            .populate_existing().one()
    if resp.status == "sent":
        return jsonify({"error": "Already sent."}), 409
    if resp.status == "drafting":
        # The answer is not changed while its draft is being written; the
        # apps show the draft first and save the text after.
        return jsonify({"error": DRAFT_IN_PROGRESS_TEXT}), 409
    # Keep AI provenance only when the text is the LLM draft verbatim —
    # the send flow always PUTs before /send, so an unconditional clear
    # here would strip the (AI-drafted) marker off every sent draft.
    if not (resp.content and resp.get_content() == content):
        resp.generated_by = None  # user-authored/edited now
    resp.set_content(content)
    resp.status = "draft"
    db.session.commit()
    return jsonify({"response": _serialize_response(resp)}), 200


@updates_bp.route("/polls/<int:poll_id>/send", methods=["POST"])
@login_required
def send_response(poll_id):
    """Opt-in 2: explicitly share the answer with the admin. The ONLY
    transition that makes a response visible to anyone but the user."""
    poll = _get_active_poll(poll_id)
    if poll is None:
        return jsonify({"error": "This poll is closed."}), 409
    resp = PollResponse.query.filter_by(
        poll_id=poll.id, user_id=current_user.id).first()
    if resp is None or not (resp.content and resp.get_content().strip()):
        return jsonify({"error": "Nothing to send yet."}), 400
    if resp.status == "drafting":
        return jsonify({"error": DRAFT_IN_PROGRESS_TEXT}), 409
    if resp.status == "sent":
        return jsonify({"response": _serialize_response(resp)}), 200

    resp.status = "sent"
    resp.sent_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"response": _serialize_response(resp)}), 200


@updates_bp.route("/polls/<int:poll_id>/decline", methods=["POST"])
@login_required
def decline_poll(poll_id):
    """'No thanks' — permanently dismisses the poll for this user."""
    poll = _get_poll_for_user(poll_id)
    resp = _get_or_create_response(poll)
    if resp.status == "sent":
        return jsonify({"error": "Already sent."}), 409
    resp.status = "declined"
    db.session.commit()
    return jsonify({"response": _serialize_response(resp)}), 200
