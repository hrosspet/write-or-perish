"""External content routes (#155 component 2 / Download substrate).

- Community Archive fetch (public API, any user, no credentials)
- X bookmarks: OAuth2 PKCE connect + sync (env-gated by X_CLIENT_ID
  until pay-per-use credits are configured) and a JSON import fallback
- Listing imported references
- Web clips from the Chrome clipper (#232): one POST per page, bearer
  token or session auth; personal API tokens are managed here too
- The iPhone share sheet's token (A.171): the app asks for one while
  signed in; it can only save a reference (/clip, /save-link)
"""
import base64
import os
import pathlib
import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import requests
from flask import (
    Blueprint, current_app, g, jsonify, redirect, request, session,
)
from flask_login import current_user, login_required
from backend.utils.error_privacy import describe_exception
from sqlalchemy.exc import IntegrityError

from backend.extensions import db
from backend.models import (
    ApiToken, ExternalAccount, ExternalItem, ExternalItemEmbedding,
    FeedPick, NEWS_PICK_SOURCE, READ_PICK_SOURCE, SOURCE_DOCUMENT, TTSChunk,
    TWEET_SOURCES, UserNotification, WORLD_RISK_PICK_SOURCE,
)
from backend.utils import document_reference, reference_log
from backend.utils.reference_rows import save_pick_row, stand_in_title
from backend.utils.api_tokens import (
    SCOPE_EXTERNAL_WRITE, SCOPE_SAVE_REFERENCE, generate_api_token,
    token_or_login_required,
)
from backend.utils.magic_link import hash_token
from backend.utils.timefmt import iso_utc
from backend.utils.web_clip import SOURCE_WEB_CLIP, classify_clip
from backend.utils.news_glean import loore_read_fields
from backend.utils.spend import require_spend_headroom
from backend.utils.api_keys import get_openai_chat_key
from backend.utils.audio_storage import clear_tts_artifacts
from backend.utils.privacy import speech_allowed, speech_refused_message
from backend.utils.external_content import x_exchange_code
from backend.utils.request_size import UPLOAD_MAX_BODY_BYTES, body_limit

# Same root as the nodes blueprint and the TTS task.
AUDIO_STORAGE_ROOT = pathlib.Path(
    os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve()

external_bp = Blueprint("external_bp", __name__)

X_AUTHORIZE_URL = "https://twitter.com/i/oauth2/authorize"
X_SCOPES = "tweet.read users.read bookmark.read offline.access"


def _serialize_item(item, with_content=False):
    """A reference for its owner. An uploaded document's title and author
    are read from its encrypted text (see utils/document_reference), and
    its `content` is the text under that header."""
    title, author, content = document_reference.display(
        item, item.get_content() or "")
    data = {
        "id": item.id,
        "source": item.source,
        # Tweet id for tweets (the reference page embeds by it); the URL
        # hash for web clips.
        "external_id": item.external_id,
        "author_handle": author,
        # The tweet author's display name when the archive has one (#435).
        "author_name": item.author_name,
        "title": title,
        "preview": content[:280] + ("…" if len(content) > 280 else ""),
        "url": item.url,
        "posted_at": iso_utc(item.posted_at) if item.posted_at else None,
        "fetched_at": iso_utc(item.fetched_at),
        # The user's own mark (see ExternalItem.read_at) and the AI's
        # surfacing history — two different things, shown side by side.
        "read_at": iso_utc(item.read_at) if item.read_at else None,
        "feedback": item.feedback,
        "feedback_at": iso_utc(item.feedback_at) if item.feedback_at else None,
        "edited_at": iso_utc(item.edited_at) if item.edited_at else None,
        "has_tts": bool(item.audio_tts_url),
        "surfaced_count": item.surfaced_count or 0,
        "last_surfaced_at": (iso_utc(item.last_surfaced_at)
                             if item.last_surfaced_at else None),
        # A glean's pick of an article (NEWS_GLEAN_V1): what Loore read
        # of it, shown above its text; None for every other reference.
        "loore_read": loore_read_fields(item),
    }
    if with_content:
        data["content"] = content
    return data


@external_bp.route("/items", methods=["GET"])
@login_required
def list_items():
    source = request.args.get("source")
    page = request.args.get("page", 1, type=int)
    per_page = min(request.args.get("per_page", 50, type=int), 200)

    # Saved references only: a tweet a Read picked that the user did not
    # save is not one (#352).
    query = ExternalItem.query.filter(
        ExternalItem.user_id == current_user.id, ExternalItem.saved())
    if source:
        query = query.filter_by(source=source)
    total = query.count()
    if request.args.get("sort") == "saved":
        # Most recently saved first — the references list on the Import
        # page, where "did my clip land?" is the question.
        order = (ExternalItem.id.desc(),)
    else:
        order = (ExternalItem.posted_at.desc().nullslast(),
                 ExternalItem.id.desc())
    items = query.order_by(*order).offset(
        (page - 1) * per_page).limit(per_page).all()

    counts = dict(
        db.session.query(ExternalItem.source, db.func.count())
        .filter(ExternalItem.user_id == current_user.id,
                ExternalItem.saved())
        .group_by(ExternalItem.source).all()
    )
    return jsonify({
        "items": [_serialize_item(i) for i in items],
        "total": total,
        "has_more": page * per_page < total,
        "counts": counts,
    }), 200


@external_bp.route("/items/<int:item_id>", methods=["GET"])
@login_required
def get_item(item_id):
    """One reference with its full stored text (Markdown for clips)."""
    item = ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()
    if item is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(_serialize_item(item, with_content=True)), 200


@external_bp.route("/items/<int:item_id>", methods=["PUT"])
@login_required
def update_item(item_id):
    """Edit a reference's title and/or text by hand, as a node is edited.

    Body: {title?, content?, regenerate_tts?}. Content, when given, must be non-empty and
    within the per-entry cap (rejected, not truncated: an edit has a UI
    to negotiate in). A changed text drops the stale embedding so the
    nightly sweep re-embeds it, and stamps edited_at so a later re-clip
    keeps the user's copy (see _upgrade_clip). An uploaded document's
    title stays in its encrypted text (utils/document_reference).
    """
    from backend.utils.node_split import NODE_CHAR_CAP
    item = ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()
    if item is None:
        return jsonify({"error": "not found"}), 404
    data = request.get_json(silent=True) or {}
    if "title" not in data and "content" not in data:
        return jsonify({"error": "title or content is required"}), 400

    is_document = item.source == SOURCE_DOCUMENT
    stored = item.get_content() or ""
    title, author, body = document_reference.display(item, stored)
    if "content" in data:
        content = data.get("content")
        if not isinstance(content, str) or not content.strip():
            return jsonify({"error": "content cannot be empty"}), 400
        if len(content) > NODE_CHAR_CAP:
            return jsonify({
                "error": (f"Content exceeds the {NODE_CHAR_CAP:,}-character "
                          f"per-entry limit."),
                "char_cap": NODE_CHAR_CAP,
            }), 422
        body = content.strip()
    if "title" in data:
        new_title = (data.get("title") or "")
        if not isinstance(new_title, str):
            return jsonify({"error": "title must be a string"}), 400
        title = new_title.strip()[:MAX_TITLE_CHARS] or None

    changed = False
    text = document_reference.compose(title, author, body) if is_document else body
    if text != stored:
        item.set_content(text)
        ExternalItemEmbedding.query.filter_by(item_id=item.id).delete()
        # Generated speech of the old text is stale. As with nodes
        # (#66) the editor asks keep-or-regenerate and sends
        # regenerate_tts=true only for the latter.
        if data.get("regenerate_tts"):
            clear_tts_artifacts(item)
        changed = True
    if not is_document and title != item.title:
        item.title = title
        changed = True
    if changed:
        item.edited_at = datetime.utcnow()
        if text != stored:
            item.pick_meta = None
        db.session.commit()
    return jsonify(_serialize_item(item, with_content=True)), 200


@external_bp.route("/items/<int:item_id>", methods=["DELETE"])
@login_required
def delete_item(item_id):
    """Remove a reference. Its embedding goes with it (explicitly, since
    SQLite tests don't enforce the FK cascade). A {quote_ext} marker that
    pointed at it renders as inaccessible, like a deleted node's quote.

    A tweet that a Read picked stays as the Read pick (#352): the row
    goes back to READ_PICK_SOURCE, out of the references, and the Read
    reply keeps quoting it with its marks and the pick's record."""
    item = ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()
    if item is None:
        return jsonify({"error": "not found"}), 404
    ExternalItemEmbedding.query.filter_by(item_id=item.id).delete()
    back = _pick_source_to_return_to(item)
    if back is not None:
        item.source = back
        db.session.commit()
        return jsonify({"deleted": True, "id": item_id,
                        "kept_as_pick": True}), 200
    owner_id = item.user_id
    TTSChunk.query.filter_by(item_id=item.id).delete()
    db.session.delete(item)
    db.session.commit()
    # Its generated speech goes with it (a reference has no grace
    # period), except a file a merged copy still plays. A file left here
    # is logged by id; the nightly audio sweep deletes it.
    from backend.utils.audio_sweep import delete_row_speech
    try:
        result = delete_row_speech("item", owner_id, item_id)
        if result.failed:
            current_app.logger.warning(
                "delete_item: %d speech file(s) of item %s not deleted (%s)",
                result.failed, item_id, ", ".join(result.errors))
    except Exception as e:
        current_app.logger.warning(
            "delete_item: speech of item %s not deleted (%s)",
            item_id, type(e).__name__)
    return jsonify({"deleted": True, "id": item_id}), 200


# What a glean's pick becomes when its owner saves it with the bookmark on
# its card, and the way back (DELETE on a saved one, here or on the
# references page). A tweet becomes "twitter_bookmark", the source the
# clipper saves a tweet as: the X bookmark sync skips a tweet it already
# holds under it (no duplicate) and deletes nothing, and the Community
# Archive fetch deletes nothing (it adds a row of its own only for a
# tweet in the user's own archive likes, as it does for a clipped tweet).
# An article (a news or World risks pick) becomes a web clip, keyed alike
# (the canonical URL's hash), holding what the pick row holds: the text
# Loore read, the outlet's description or Sentinel's summary.
SAVED_SOURCE_OF_PICK = {
    READ_PICK_SOURCE: "twitter_bookmark",
    NEWS_PICK_SOURCE: SOURCE_WEB_CLIP,
    WORLD_RISK_PICK_SOURCE: SOURCE_WEB_CLIP,
}
# The pick row a saved one goes back to, by the kind of its glean's pick.
PICK_SOURCE_OF_KIND = {
    reference_log.KIND_READ: READ_PICK_SOURCE,
    reference_log.KIND_NEWS: NEWS_PICK_SOURCE,
    reference_log.KIND_WORLD_RISK: WORLD_RISK_PICK_SOURCE,
}


def _pick_source_to_return_to(item):
    """The pick source a saved reference goes back to when its owner
    removes it, or None (it is then deleted): a tweet a Read picked (#352)
    and an article a news or World risks glean picked (NEWS_GLEAN_V1)
    stay the glean's pick, with their marks and the pick's record, unless
    the user has another row of that pick already."""
    if not item.is_saved:
        return None
    kinds = {k for (k,) in db.session.query(FeedPick.kind).filter_by(
        external_item_id=item.id).distinct().all()}
    for kind in (reference_log.KIND_READ, reference_log.KIND_NEWS,
                 reference_log.KIND_WORLD_RISK):
        if kind not in kinds:
            continue
        if kind != reference_log.KIND_READ and item.source != SOURCE_WEB_CLIP:
            continue
        back = PICK_SOURCE_OF_KIND[kind]
        if ExternalItem.query.filter_by(
                user_id=item.user_id, source=back,
                external_id=item.external_id).first() is None:
            return back
    return None


@external_bp.route("/items/<int:item_id>/save", methods=["POST", "DELETE"])
@login_required
def save_glean_pick(item_id):
    """The bookmark on a glean's pick card, for the pick's owner only.

    POST saves the pick as a reference in place (save_pick_row), so its
    read mark, verdicts and FeedPick links stay: a tweet as
    "twitter_bookmark", an article as a web clip (SAVED_SOURCE_OF_PICK).
    saved_at and fetched_at move as for a clip, so the saved references'
    digest and the embedding sweep take it up. Saving a saved one is a
    no-op. DELETE takes a saved pick back to the pick row, as removing it
    from the references does; a reference that was never a glean's pick
    is refused (it is deleted on its own page). Answers {saved, id,
    source}."""
    item = ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()
    if item is None:
        return jsonify({"error": "not found"}), 404
    if request.method == "DELETE":
        if not item.is_saved:
            return jsonify({"saved": False, "id": item.id,
                            "source": item.source}), 200
        back = _pick_source_to_return_to(item)
        if back is None:
            return jsonify({"error": "This reference is not a glean's "
                                     "pick: remove it on its page."}), 400
        item.source = back
        ExternalItemEmbedding.query.filter_by(item_id=item.id).delete()
        db.session.commit()
        return jsonify({"saved": False, "id": item.id,
                        "source": item.source}), 200
    if item.is_saved:
        return jsonify({"saved": True, "id": item.id,
                        "source": item.source}), 200
    target = SAVED_SOURCE_OF_PICK.get(item.source)
    if target is None:
        return jsonify({"error": "This item cannot be saved."}), 400
    other = ExternalItem.query.filter_by(
        user_id=item.user_id, source=target,
        external_id=item.external_id).first()
    if other is not None:
        # Saved already as another row (a race with a clip or a sync).
        return jsonify({"error": "It is in your references already.",
                        "id": other.id}), 409
    save_pick_row(item, target)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "It is in your references already."}), 409
    return jsonify({"saved": True, "id": item.id, "source": item.source}), 200


# ── Reference TTS (same contract as /nodes/<id> and /profile/<id>) ──────

def _owned_item_or_404(item_id):
    return ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()


@external_bp.route("/items/<int:item_id>/audio", methods=["GET"])
@login_required
def get_item_audio(item_id):
    """Generated speech for a reference, if any (SpeakerIcon's first
    call). A reference never has an original recording."""
    item = _owned_item_or_404(item_id)
    if item is None:
        return jsonify({"error": "not found"}), 404
    if item.audio_tts_url:
        return jsonify({"tts_url": item.audio_tts_url}), 200
    if item.tts_task_status in ("pending", "processing"):
        return jsonify({
            "status": "generating",
            "progress": item.tts_task_progress or 0,
            "task_id": item.tts_task_id,
        }), 202
    return jsonify({"error": "No audio for this reference"}), 404


@external_bp.route("/items/<int:item_id>/tts", methods=["POST"])
@login_required
@require_spend_headroom
def generate_item_tts(item_id):
    """Queue TTS generation for a reference; 200 when it already exists."""
    item = _owned_item_or_404(item_id)
    if item is None:
        return jsonify({"error": "not found"}), 404
    if item.audio_tts_url:
        return jsonify({"message": "TTS already available",
                        "tts_url": item.audio_tts_url}), 200
    if item.tts_task_status in ("pending", "processing"):
        return jsonify({"message": "TTS generation already in progress",
                        "task_id": item.tts_task_id,
                        "status": item.tts_task_status}), 202
    # Payments on and no AI replies for this account (#438): no new
    # speech; speech already made stays playable above.
    from backend.utils.subscriptions import refuse_without_paid_features
    refused = refuse_without_paid_features(current_user)
    if refused is not None:
        return refused
    # New speech sends the text to a model. A reference has no AI usage
    # of its own: the account's Default AI usage decides, as for a node
    # its own (speech_allowed). Speech already made stays playable above.
    if not speech_allowed(item, current_user):
        return jsonify({"error": speech_refused_message(
            item, current_user)}), 403
    if not get_openai_chat_key(current_app.config):
        return jsonify({"error": "TTS not configured (missing API key)"}), 500

    from backend.tasks.tts import generate_tts_audio_for_item
    # A conditional UPDATE: of requests at the same moment one queues the
    # task, the others follow the run in progress.
    from backend.utils.audio_storage import claim_tts_start
    if not claim_tts_start(ExternalItem, item.id):
        db.session.refresh(item)
        if item.audio_tts_url:
            return jsonify({"message": "TTS already available",
                            "tts_url": item.audio_tts_url}), 200
        return jsonify({"message": "TTS generation already in progress",
                        "task_id": item.tts_task_id,
                        "status": item.tts_task_status}), 202
    task = generate_tts_audio_for_item.delay(
        item.id, str(AUDIO_STORAGE_ROOT), requesting_user_id=current_user.id)
    item.tts_task_id = task.id
    db.session.commit()
    return jsonify({"message": "TTS generation started",
                    "task_id": task.id, "status": "pending"}), 202


@external_bp.route("/items/<int:item_id>/tts-status", methods=["GET"])
@login_required
def get_item_tts_status(item_id):
    """Polling fallback for the SSE stream."""
    item = _owned_item_or_404(item_id)
    if item is None:
        return jsonify({"error": "not found"}), 404
    if item.tts_task_id:
        try:
            from backend.celery_app import celery
            task = celery.AsyncResult(item.tts_task_id)
            if task.state == "SUCCESS" and item.tts_task_status != "completed":
                item.tts_task_status = "completed"
                db.session.commit()
            elif task.state in ("FAILURE", "REVOKED") and item.tts_task_status != "failed":
                item.tts_task_status = "failed"
                db.session.commit()
        except Exception as e:  # Celery unreachable: answer from the DB
            current_app.logger.warning(
                "Failed to check Celery task status: %s", describe_exception(e))
    data = {
        "status": item.tts_task_status,
        "progress": item.tts_task_progress or 0,
        "task_id": item.tts_task_id,
        "item": {"id": item.id},
    }
    if item.tts_task_status == "completed":
        data["item"]["audio_tts_url"] = item.audio_tts_url
    response = jsonify(data)
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


@external_bp.route("/items/<int:item_id>/tts-chapters", methods=["GET"])
@login_required
def get_item_tts_chapters(item_id):
    """Chapter list for a reference's TTS, built from its TTSChunk rows
    exactly as for nodes (#145)."""
    item = _owned_item_or_404(item_id)
    if item is None:
        return jsonify({"error": "not found"}), 404
    from backend.utils.audio_processing import tts_chapters
    chunks = TTSChunk.query.filter_by(item_id=item_id).order_by(
        TTSChunk.chunk_index).all()
    return jsonify({"chapters": tts_chapters(chunks)}), 200


@external_bp.route("/items/<int:item_id>/read", methods=["POST", "DELETE"])
@login_required
def mark_item_read(item_id):
    """POST marks the reference read (idempotent: an already-read item
    keeps its original read_at); DELETE clears the mark.

    Body (optional): {node_id, via}. node_id is the reply the reference
    was shown in, via "open" says the mark came from opening the post.
    Each call is logged for the recommendation record (#352): an open
    always, a read or unread mark when it changes the state."""
    item = ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()
    if item is None:
        return jsonify({"error": "not found"}), 404
    data = request.get_json(silent=True) or {}
    node_id = reference_log.reply_node_id(data.get("node_id"),
                                          current_user.id)
    if request.method == "POST":
        if data.get("via") == "open":
            reference_log.record_action(
                item, reference_log.ACTION_OPEN, node_id=node_id)
        elif item.read_at is None:
            reference_log.record_action(
                item, reference_log.ACTION_READ, node_id=node_id)
        if item.read_at is None:
            item.read_at = datetime.utcnow()
    else:
        if item.read_at is not None:
            reference_log.record_action(
                item, reference_log.ACTION_UNREAD, node_id=node_id)
        item.read_at = None
    db.session.commit()
    return jsonify({
        "id": item.id,
        "read_at": iso_utc(item.read_at) if item.read_at else None,
    }), 200


FEEDBACK_VALUES = ("good", "bad")


def apply_item_feedback(item, value, node_id=None):
    """Give *item* (the user's ExternalItem) the verdict *value* ('good',
    'bad' or None to clear), logged with the reply it was given in
    (*node_id*, already checked with reference_log.reply_node_id): which
    recommendations it counts for is decided in reference_log (#352). A
    verdict also marks the reference read; clearing one leaves the read
    mark alone. The tweet half of a gleaning pick's verdict
    (routes/nodes.py, set_pick_verdict) goes through here too. Adds to
    the session; the caller commits."""
    reference_log.record_action(
        item, reference_log.ACTION_VERDICT, value=value, node_id=node_id)
    item.feedback = value
    item.feedback_at = datetime.utcnow() if value else None
    if value and item.read_at is None:
        item.read_at = item.feedback_at


@external_bp.route("/items/<int:item_id>/feedback", methods=["POST"])
@login_required
def set_item_feedback(item_id):
    """Record the user's verdict on Loore surfacing this reference:
    {"feedback": "good" | "bad" | null}. Null clears it. A verdict also
    marks the reference read (you judged it, you saw it); an already-read
    item keeps its read_at, and clearing the verdict leaves the read mark
    alone. The response carries read_at so the page can follow."""
    item = ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()
    if item is None:
        return jsonify({"error": "not found"}), 404
    data = request.get_json(silent=True) or {}
    value = data.get("feedback")
    if value is not None and value not in FEEDBACK_VALUES:
        return jsonify({"error": "feedback must be 'good', 'bad' or null"}), 400
    apply_item_feedback(
        item, value,
        node_id=reference_log.reply_node_id(data.get("node_id"),
                                            current_user.id))
    db.session.commit()
    return jsonify({
        "id": item.id,
        "feedback": item.feedback,
        "feedback_at": iso_utc(item.feedback_at) if item.feedback_at else None,
        "read_at": iso_utc(item.read_at) if item.read_at else None,
    }), 200


# ── Community Archive fetches (heuristics, listed in the PR) ──────────────
# One fetch of an account is queued or running at a time: the key (a run
# lock, utils/run_locks) names its task and handle, and the job frees it
# when it ends. The route takes it for CA_FETCH_QUEUED_TTL, while the job
# waits on the background queue behind imports and profile jobs (a job
# still waiting after it lets another fetch through). The job holds it
# with CA_FETCH_RUNNING_TTL and refreshes it every CA_FETCH_BEAT_SECONDS
# from a thread, through every page and the saving after them; a job that
# was stopped frees the account CA_FETCH_RUNNING_TTL after its last beat,
# and a new press frees it at once when Celery says the job ended, or when
# it started and has not beaten for three beats (run_locks.job_over).
CA_FETCH_LOCK_KEY = "loore:ca_fetch:{user_id}"
CA_FETCH_QUEUED_TTL = 15 * 60
CA_FETCH_RUNNING_TTL = 2 * 60
CA_FETCH_BEAT_SECONDS = 20
# Fetches one account may start a day: a person looks up several handles
# in one sitting, and fetches one again later for its new tweets.
CA_FETCHES_PER_DAY = 20
CA_FETCH_COUNT_KEY = "loore:ca_fetch_count:{user_id}"
CA_FETCH_DEFAULT_ITEMS = 2000
CA_FETCH_MAX_ITEMS = 10000
CA_FETCH_RUNNING_MESSAGE = (
    "Loore is still fetching @{handle} from the Community Archive. Try "
    "another handle when it has finished; its tweets appear below as they "
    "arrive.")
CA_FETCHES_PER_DAY_MESSAGE = (
    "You fetched from the Community Archive many times today. Please try "
    "again tomorrow.")


def ca_fetch_token(task_id, username):
    """The fetch key's value: the task and the handle it fetches."""
    return f"{task_id}:{(username or '').strip().lstrip('@').lower()}"


def ca_fetch_key(user_id, task_id, username):
    """The account's fetch key as the job *task_id* holds it (from its
    start on, with CA_FETCH_RUNNING_TTL)."""
    from backend.utils import run_locks
    lock = run_locks.RunLock(CA_FETCH_LOCK_KEY.format(user_id=user_id),
                             ca_fetch_token(task_id, username),
                             CA_FETCH_RUNNING_TTL)
    lock.adopt()
    return lock


def release_ca_fetch(user_id, task_id, username):
    """Free the account's fetch key, when it is this job's (another's
    value stays). Without Redis there is nothing to free."""
    ca_fetch_key(user_id, task_id, username).release()


def _ca_fetch_running_response(held, username):
    """A fetch while another of this account is queued or running: the
    same handle answers as its first press did (the apps then show the
    counts as they grow), another is refused."""
    task_id, _, handle = held.partition(":")
    if handle == username.lower():
        return jsonify({"task_id": task_id, "status": "pending",
                        "already_running": True}), 202
    return jsonify({"error": CA_FETCH_RUNNING_MESSAGE.format(handle=handle),
                    "code": "fetch_running"}), 409


@external_bp.route("/community-archive/fetch", methods=["POST"])
@login_required
def fetch_community_archive_route():
    """Queue a fetch of a handle's tweets from the Community Archive.
    One fetch of an account at a time, CA_FETCHES_PER_DAY a day;
    max_items a whole number, at most CA_FETCH_MAX_ITEMS."""
    import uuid
    from backend.utils import run_locks

    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    username = data.get("username")
    username = (username if isinstance(username, str) else "")
    username = username.strip().lstrip("@")
    if not username:
        return jsonify({"error": "username is required"}), 400
    max_items = data.get("max_items", CA_FETCH_DEFAULT_ITEMS)
    if (isinstance(max_items, bool) or not isinstance(max_items, int)
            or max_items < 1):
        return jsonify({"error": "max_items must be a whole number from 1 "
                        f"to {CA_FETCH_MAX_ITEMS:,}"}), 400
    max_items = min(max_items, CA_FETCH_MAX_ITEMS)

    key = CA_FETCH_LOCK_KEY.format(user_id=current_user.id)
    held = run_locks.holder(key)
    if held and run_locks.job_over(key, held.partition(":")[0],
                                   CA_FETCH_RUNNING_TTL,
                                   3 * CA_FETCH_BEAT_SECONDS):
        # Its job ended or was stopped without freeing it (a deploy).
        run_locks.free_if_held_by(key, held)
        held = None
    if held:
        return _ca_fetch_running_response(held, username)
    started = run_locks.count(
        CA_FETCH_COUNT_KEY.format(user_id=current_user.id), 24 * 3600)
    if started is not None and started > CA_FETCHES_PER_DAY:
        return jsonify({"error": CA_FETCHES_PER_DAY_MESSAGE,
                        "code": "too_many_fetches"}), 429

    task_id = str(uuid.uuid4())
    lock = run_locks.RunLock(key, ca_fetch_token(task_id, username),
                             CA_FETCH_QUEUED_TTL)
    if not lock.acquire():  # another press got there first
        held = run_locks.holder(key)
        if held:
            return _ca_fetch_running_response(held, username)
        return jsonify({"error": CA_FETCH_RUNNING_MESSAGE.format(
            handle=username.lower()), "code": "fetch_running"}), 409
    from backend.tasks.external_sync import fetch_community_archive
    try:
        fetch_community_archive.apply_async(
            args=(current_user.id, username),
            kwargs={"max_items": max_items}, task_id=task_id)
    except Exception as e:
        lock.release()
        current_app.logger.exception(
            "Could not queue the Community Archive fetch: %s",
            describe_exception(e))
        return jsonify({"error": "Could not start the fetch. Please try "
                        "again."}), 500
    return jsonify({"task_id": task_id, "status": "pending"}), 202


# The hosts a bookmarked tweet's own link is on (X and its old name).
_TWEET_HOSTS = frozenset({
    "twitter.com", "www.twitter.com", "mobile.twitter.com",
    "x.com", "www.x.com", "mobile.x.com",
})
# ExternalItem.url's column size.
_URL_MAX_CHARS = 512


def _bookmark_link(url, tweet_id):
    """The link a bookmarked tweet is stored with: the export's own when
    it is an http(s) link to the tweet's site that fits the column, else
    the tweet's link built from its id."""
    if isinstance(url, str) and len(url) <= _URL_MAX_CHARS:
        try:
            parts = urlsplit(url)
        except ValueError:
            parts = None
        if (parts is not None and parts.scheme in ("http", "https")
                and (parts.hostname or "") in _TWEET_HOSTS):
            return url
    return f"https://twitter.com/i/status/{tweet_id}"


@external_bp.route("/bookmarks/import", methods=["POST"])
@body_limit(UPLOAD_MAX_BODY_BYTES)
@login_required
def import_bookmarks_json():
    """JSON import fallback for X bookmarks (no API credits needed).

    Accepts a flexible array of objects; recognizes common shapes from
    bookmark-export browser scripts: {id|tweet_id|url, text|full_text,
    author|username|screen_name, created_at}.
    """
    payload = request.get_json(silent=True)
    if payload is None and "file" in request.files:
        try:
            payload = json.load(request.files["file"].stream)
        except (ValueError, UnicodeDecodeError):
            return jsonify({"error": "File is not valid JSON"}), 400
    if isinstance(payload, dict):
        payload = payload.get("bookmarks") or payload.get("data")
    if not isinstance(payload, list):
        return jsonify({"error": (
            "Provide a JSON array of bookmarks (or {bookmarks: [...]}).")
        }), 400

    from backend.tasks.external_sync import _upsert_items

    def _enrich_content(entry, text):
        """Fold the exporter's enrichment fields (quoted tweet, link card,
        media, expanded links) into the stored content — the embedding and
        the quote card both need the bookmark's actual meaning, which for
        link/media tweets isn't in the surface text."""
        parts = []
        # Trailing t.co media stub is redundant once media is captured.
        media = entry.get("media") or []
        if media:
            text = re.sub(r"\s*https://t\.co/\S+$", "", text or "")
        if text:
            parts.append(text)
        quoted = entry.get("quoted") or {}
        if isinstance(quoted, dict) and quoted.get("text"):
            q_author = quoted.get("author") or "unknown"
            parts.append(f"[Quoting @{q_author}: {quoted['text']}]")
        card = entry.get("card") or {}
        if isinstance(card, dict) and (card.get("title")
                                       or card.get("description")):
            bits = " — ".join(
                b for b in (card.get("title"), card.get("description"))
                if b)
            domain = f" ({card['domain']})" if card.get("domain") else ""
            parts.append(f"[Link: {bits}{domain}]")
        for m in media:
            if not isinstance(m, dict):
                continue
            kind = m.get("type") or "media"
            alt = f": {m['alt']}" if m.get("alt") else ""
            parts.append(f"[{kind}{alt}]")
        links = [ln for ln in (entry.get("links") or [])
                 if isinstance(ln, str)]
        # Links already present in the (expanded) text add nothing.
        fresh_links = [ln for ln in links if ln not in (text or "")]
        if fresh_links:
            parts.append("[Links: " + " ".join(fresh_links) + "]")
        return "\n".join(parts)

    def _normalize(entry):
        if not isinstance(entry, dict):
            return None
        text = entry.get("text") or entry.get("full_text")
        tweet_id = entry.get("id") or entry.get("tweet_id")
        url = entry.get("url")
        if not tweet_id and url and "/status/" in str(url):
            tweet_id = str(url).rstrip("/").split("/status/")[-1].split("?")[0]
        if not tweet_id:
            return None
        text = _enrich_content(entry, str(text) if text else "")
        if not text:
            return None
        handle = (entry.get("author") or entry.get("username")
                  or entry.get("screen_name"))
        posted_at = None
        if entry.get("created_at"):
            try:
                posted_at = datetime.fromisoformat(
                    str(entry["created_at"]).replace("Z", "+00:00")
                ).replace(tzinfo=None)
            except (ValueError, TypeError):
                pass
        return {
            "external_id": str(tweet_id),
            "author_handle": handle,
            "content": text,
            "url": _bookmark_link(url, tweet_id),
            "posted_at": posted_at,
        }

    items = [n for n in (_normalize(e) for e in payload) if n]
    created, skipped = _upsert_items(
        current_user.id, "twitter_bookmark", items)
    return jsonify({
        "created": created, "skipped": skipped,
        "unrecognized": len(payload) - len(items),
    }), 200


# ── X OAuth2 PKCE connect (env-gated) ────────────────────────────────────

def _frontend_url(path):
    """Absolute SPA URL for post-OAuth redirects. The callback runs on the
    backend origin; a relative redirect 404s in dev (SPA lives on another
    port) and only works in prod by the grace of same-origin nginx."""
    from flask import current_app
    base = (current_app.config.get("FRONTEND_URL") or "").rstrip("/")
    return f"{base}{path}"


def _x_configured():
    return bool(current_app.config.get("X_CLIENT_ID"))


@external_bp.route("/twitter/status", methods=["GET"])
@login_required
def twitter_status():
    account = ExternalAccount.query.filter_by(
        user_id=current_user.id, provider="twitter").first()
    return jsonify({
        "configured": _x_configured(),
        "connected": bool(account and account.get_access_token()),
        "revoked": bool(account and account.revoked_at),
        "handle": account.handle if account else None,
        "last_synced_at": (iso_utc(account.last_synced_at)
                           if account and account.last_synced_at else None),
        "last_sync_created": (account.last_sync_created
                              if account else None),
    }), 200


@external_bp.route("/twitter/connect", methods=["GET"])
@login_required
def twitter_connect():
    if not _x_configured():
        return jsonify({"error": (
            "X API is not configured (set X_CLIENT_ID / X_REDIRECT_URI)."
        )}), 503
    # Payments on (#438): connecting reads the account from X (billed),
    # and the bookmarks it is for are not synced without the paid set.
    from backend.utils.subscriptions import ai_replies_allowed
    if not ai_replies_allowed(current_user):
        return redirect(_frontend_url("/references?x_connect=failed"))

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    session["x_oauth"] = {"verifier": verifier, "state": state}

    from urllib.parse import urlencode
    params = urlencode({
        "response_type": "code",
        "client_id": current_app.config["X_CLIENT_ID"],
        "redirect_uri": current_app.config["X_REDIRECT_URI"],
        "scope": X_SCOPES,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return redirect(f"{X_AUTHORIZE_URL}?{params}")


@external_bp.route("/twitter/callback", methods=["GET"])
@login_required
def twitter_callback():
    stash = session.pop("x_oauth", None)
    if (not stash or request.args.get("state") != stash["state"]
            or not request.args.get("code")):
        return redirect(_frontend_url("/references?x_connect=failed"))

    try:
        tokens = x_exchange_code(
            current_app.config["X_CLIENT_ID"],
            request.args["code"],
            current_app.config["X_REDIRECT_URI"],
            stash["verifier"],
            current_app.config.get("X_CLIENT_SECRET"),
        )

        me = requests.get(
            "https://api.twitter.com/2/users/me",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
            timeout=30,
        )
        me.raise_for_status()
        me_data = me.json().get("data", {})
    except requests.RequestException as exc:
        # The traceback (its frame says which call failed: the token
        # exchange or /users/me) and X's HTTP status, not the response
        # body; the traceback carries no message
        status = getattr(getattr(exc, "response", None), "status_code", None)
        current_app.logger.exception(
            "X OAuth callback failed (status %s)", status)
        return redirect(_frontend_url("/references?x_connect=failed"))

    account = ExternalAccount.query.filter_by(
        user_id=current_user.id, provider="twitter").first()
    if account is None:
        account = ExternalAccount(
            user_id=current_user.id, provider="twitter")
        db.session.add(account)
    account.set_tokens(tokens["access_token"], tokens.get("refresh_token"))
    if tokens.get("expires_in"):
        account.token_expires_at = (
            datetime.utcnow() + timedelta(seconds=int(tokens["expires_in"])))
    account.external_user_id = me_data.get("id")
    account.handle = me_data.get("username")
    account.revoked_at = None  # fresh consent supersedes any revocation
    # The "X disconnected" notice is answered by reconnecting — don't keep
    # showing it in the updates window after the user already fixed it.
    for notice in UserNotification.query.filter_by(
            user_id=current_user.id, type="x_disconnected",
            status="unread").all():
        notice.status = "read"
        notice.read_at = datetime.utcnow()
    from backend.models import APICostLog
    from backend.utils.cost import X_USER_READ_COST_MICRODOLLARS
    db.session.add(APICostLog(
        user_id=current_user.id,
        model_id="x-api/users-me",
        request_type="x_oauth_connect",
        input_tokens=0,
        output_tokens=0,
        # /users/me is one user read ($0.010 pay-per-use, #271).
        cost_microdollars=X_USER_READ_COST_MICRODOLLARS,
    ))
    db.session.commit()
    return redirect(_frontend_url("/references?x_connect=ok"))


@external_bp.route("/twitter/sync", methods=["POST"])
@login_required
def twitter_sync():
    # Payments on (#438): reading bookmarks from X is billed, so no sync
    # without the paid set (the nightly sync skips such accounts too).
    from backend.utils.subscriptions import refuse_billed_call
    refused = refuse_billed_call(current_user, "sync")
    if refused is not None:
        return refused
    account = ExternalAccount.query.filter_by(
        user_id=current_user.id, provider="twitter").first()
    if account is None or not account.get_access_token():
        return jsonify({"error": "X account not connected"}), 400
    # Each sync reads from the paid X API: at most
    # X_BOOKMARK_SYNCS_PER_DAY by hand (utils/billing_limits); the
    # nightly sync is not counted.
    from backend.utils import billing_limits
    try:
        billing_limits.check_and_count(current_user, "x_bookmark_sync")
    except billing_limits.TooManyBillingRequests:
        return jsonify({"error": billing_limits.TOO_MANY_X_SYNCS_MESSAGE,
                        "code": "too_many_syncs"}), 429
    from backend.tasks.external_sync import sync_twitter_bookmarks
    task = sync_twitter_bookmarks.delay(current_user.id)
    return jsonify({"task_id": task.id, "status": "pending"}), 202


# ── Web clips (Chrome clipper, #232) ─────────────────────────────────────

# Same bound as an authored entry: a clip is one node's worth of text at
# most. The extension truncates before sending; the server truncates
# again rather than rejecting, because a one-keypress clip has no UI in
# which to negotiate.
MAX_TOKENS_PER_USER = 10  # active tokens; a sanity bound, not a plan limit
MAX_TITLE_CHARS = 512
# New pages and posts one account may save through the clipper in a day
# (a counter that begins with the day's first new clip). The extension
# saves one page per key press: one a minute for eight hours is 480.
# Saving a page again is not counted, and neither are the bookmark sync,
# Community Archive fetches and document uploads.
CLIPS_PER_DAY = 500
CLIP_COUNT_KEY = "loore:clip_count:{user_id}"
# The extension shows `error` after "Loore answered 429:".
CLIPS_PER_DAY_MESSAGE = (
    "You saved many pages today. Please try again tomorrow")


def _clip_answer(payload, status, url=None):
    """The clip route's answer. The extension reads `created`, `updated`,
    `source` and `truncated`; a request made with a token gets those and
    not the reference's id or its stored title. A token's answer names
    the kind of the link it sent (*url*), not the stored reference's."""
    if g.api_token is not None:
        payload.pop("id", None)
        payload.pop("title", None)
        payload.pop("item", None)
        if url and "source" in payload:
            payload["source"] = classify_clip(url)[0]
    return jsonify(payload), status


def _parse_posted_at(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except (ValueError, TypeError):
        return None


def _upgrade_clip(item, content, title, author, posted_at, author_name=None):
    """Replace a known reference's text with a strictly longer capture.

    Longer, not merely different: a re-clip whose extraction came back
    short (a collapsed thread, a paywall interstitial) must not clobber
    a good copy. Metadata is only filled in where it was missing. The
    stale embedding is dropped so the nightly sweep re-embeds the new
    text. Returns True when anything changed (one decrypt of the stored
    text — a single user-initiated item, not a corpus loop).
    """
    if item.edited_at is not None:
        # The user rewrote this one by hand; their copy stands.
        return False
    if len(content) <= len(item.get_content() or ""):
        return False
    item.set_content(content)
    # No longer what a glean read (NEWS_GLEAN_V1): the user's own capture.
    item.pick_meta = None
    item.fetched_at = datetime.utcnow()
    # A stand-in title (a link saved before its text could be read) gives
    # way to the real one; a tweet's goes (tweets have none).
    if stand_in_title(item):
        item.title = title or (None if item.source in TWEET_SOURCES
                               else item.title)
    elif title and not item.title:
        item.title = title
    if author and not item.author_handle:
        item.author_handle = author
    if posted_at and not item.posted_at:
        item.posted_at = posted_at
    if author_name and not item.author_name:
        item.author_name = author_name
    ExternalItemEmbedding.query.filter_by(item_id=item.id).delete()
    return True


@external_bp.route("/clip", methods=["POST"])
@token_or_login_required(SCOPE_EXTERNAL_WRITE, SCOPE_SAVE_REFERENCE)
def clip():
    """Save one web page (or tweet) as an external item.

    Body: {url, content, title?, author?, posted_at?, author_protected?}.
    The caller (the Chrome clipper, or the iPhone share sheet from Safari,
    A.171) sends the page's text as the person sees it; how it is stored
    is save_clip's, shared with "Save a link" (save_link).

    A request made with a token (either scope) is answered here only
    while the account has "External references" on
    (token_or_login_required gives the 403 otherwise). A request made
    with the session is not checked.
    """
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    content = data.get("content")
    if not url or not url.lower().startswith(("http://", "https://")):
        return jsonify({"error": "url is required"}), 400
    if not isinstance(content, str) or not content.strip():
        return jsonify({"error": "content is required"}), 400
    payload, status = save_clip(
        g.api_user, url, content, title=data.get("title"),
        author=data.get("author"),
        posted_at=_parse_posted_at(data.get("posted_at")),
        # The extension reports a protected-account lock it SAW next to
        # the tweet's author (`author_protected: true`) and nothing
        # otherwise, so absence means unknown, never public; the nightly
        # sweep asks X.
        author_protected=data.get("author_protected") is True,
        client_text=True)
    return _clip_answer(payload, status, url)


def save_clip(user, url, content, title=None, author=None, posted_at=None,
              author_protected=False, author_name=None, client_text=False):
    """Store one page or tweet for *user* as a saved reference: the
    clipper's route (clip) and "Save a link" (save_link) both store
    through here, so the two cannot drift. Returns (payload, status).

    The URL decides the source (see backend.utils.web_clip). Saving a
    known URL again is a 200, so the extension can be pressed twice
    safely, also when the two presses overlap: a no-op when the stored
    text is at least as long, otherwise the stored text is replaced
    (_upgrade_clip). The X bookmark sync stores the API's truncated
    `text` for long posts; the extension reads the full rendered post,
    and the reference should hold the fuller of the two. The text is cut
    at NODE_CHAR_CAP. *content* is empty only for a link saved without
    its text (a page Loore could not read): a later save that reads the
    page, or the person's edit, fills it in. New references count
    towards CLIPS_PER_DAY.

    *client_text*: the text came with the request (the clip route).
    Text supplied by the caller is not marked as coming from a public
    source: a tweet row it is written to gets public_source False.
    """
    from backend.utils.node_split import NODE_CHAR_CAP
    content = content or ""
    truncated = len(content) > NODE_CHAR_CAP
    if truncated:
        content = content[:NODE_CHAR_CAP]
    content = content.strip()
    title = (title or "").strip()[:MAX_TITLE_CHARS] or None
    author = (author or "").strip().lstrip("@")[:64] or None
    author_name = (author_name or "").strip()[:128] or None

    source, external_id, canon = classify_clip(url)
    # Saving again a reference "Delete all my content" hid makes it the
    # user's again (#268) instead of failing on the hidden row.
    from backend.utils.hidden_rows import reclaim_external_items
    reclaim_external_items(user.id, [external_id])

    def reclip(existing):
        updated = _upgrade_clip(existing, content, title, author, posted_at,
                                author_name)
        locked = ((author_protected or (updated and client_text))
                  and existing.public_source is not False)
        if locked:
            # Learned late, or the account went protected since the sync
            # vouched for it: private wins, whichever came first. Text the
            # caller supplied is not marked as from a public source.
            existing.public_source = False
        if updated or locked:
            db.session.commit()
        return {
            "created": False, "updated": updated, "id": existing.id,
            "source": source, "title": existing.title,
            "truncated": truncated if updated else False,
        }, 200

    def lookup():
        return ExternalItem.query.filter_by(
            user_id=user.id, source=source, external_id=external_id).first()

    existing = lookup()
    if existing is not None:
        return reclip(existing)

    from backend.utils import run_locks
    new_today = run_locks.count(
        CLIP_COUNT_KEY.format(user_id=user.id), 24 * 3600)
    if new_today is not None and new_today > CLIPS_PER_DAY:
        return {"error": CLIPS_PER_DAY_MESSAGE, "code": "too_many_clips"}, 429

    if source in TWEET_SOURCES:
        # A tweet a Read picked becomes the saved reference in place, so
        # the read mark and verdict given on the pick stay with it (#352).
        pick_row = ExternalItem.query.filter_by(
            user_id=user.id, source=READ_PICK_SOURCE,
            external_id=external_id).first()
        if pick_row is not None:
            save_pick_row(pick_row, source)
            written = _upgrade_clip(pick_row, content, title, author,
                                    posted_at, author_name)
            if author_protected or (written and client_text):
                pick_row.public_source = False
            db.session.commit()
            return {
                "created": True, "id": pick_row.id, "source": source,
                "title": pick_row.title, "truncated": truncated,
            }, 201
    elif source == SOURCE_WEB_CLIP:
        # An article a news glean picked (NEWS_GLEAN_V1) becomes the saved
        # clip in place, keyed alike (the canonical URL's hash), so its
        # read mark and verdicts stay with it. A clip is whatever the tab
        # showed: assessed, not vouched public, like any other clip.
        pick_row = ExternalItem.query.filter_by(
            user_id=user.id, source=NEWS_PICK_SOURCE,
            external_id=external_id).first()
        if pick_row is not None:
            save_pick_row(pick_row, source)
            _upgrade_clip(pick_row, content, title, author, posted_at,
                          author_name)
            pick_row.public_source = False
            db.session.commit()
            return {
                "created": True, "id": pick_row.id, "source": source,
                "title": pick_row.title, "truncated": truncated,
            }, 201

    item = ExternalItem(
        user_id=user.id, source=source, external_id=external_id,
        author_handle=author, author_name=author_name, title=title,
        url=canon, posted_at=posted_at,
        # A page is whatever tab was open (private pages included):
        # assessed, not vouched. A tweet is not public when its author
        # wore a lock; otherwise unknown until the nightly sweep asks X.
        public_source=(False if (source == SOURCE_WEB_CLIP or author_protected
                                 or (client_text and content))
                       else None),
    )
    item.set_content(content)
    db.session.add(item)
    try:
        db.session.commit()
    except IntegrityError:
        # A second press of the clip key raced this request past the
        # lookup above and saved the page first: answer as a re-clip
        # instead of a 500 for a page that is in fact saved.
        db.session.rollback()
        existing = lookup()
        if existing is None:
            raise
        return reclip(existing)
    return {
        "created": True, "id": item.id, "source": source,
        "title": title, "truncated": truncated,
    }, 201


# ── Save a link (the References page's field, web and iPhone) ──────────

# Links one account may ask Loore to open in an hour: every request whose
# link passes the first check counts, saved or not. Someone pasting links
# one by one saves a few a minute at most; the bound keeps Loore from
# being used to send many requests to another site. New references also
# count towards CLIPS_PER_DAY, shared with the clipper.
SAVE_LINKS_PER_HOUR = 60
SAVE_LINK_COUNT_KEY = "loore:save_link_count:{user_id}"
SAVE_LINKS_PER_HOUR_MESSAGE = (
    "You saved many links in the last hour. Try again later.")
# One save at a time reads outside for an account: a second answers at
# once. The key ends by itself after SAVE_LINK_LOCK_SECONDS, a little
# more than the outside part (saved_links.LINK_SAVE_SECONDS) and the
# extraction (LINK_EXTRACT_SECONDS) take at most.
SAVE_LINK_LOCK_KEY = "loore:save_link_running:{user_id}"
SAVE_LINK_LOCK_SECONDS = 25
SAVE_LINK_RUNNING_MESSAGE = (
    "A link is still being saved. Try again in a moment.")
# The answer's `reason` when a tweet's text was found nowhere.
REASON_TWEET_UNAVAILABLE = "tweet_unavailable"


@external_bp.route("/save-link", methods=["POST"])
@token_or_login_required(SCOPE_EXTERNAL_WRITE, SCOPE_SAVE_REFERENCE)
def save_link():
    """Save the page at a link as a reference: Loore opens the page itself
    (backend.utils.saved_links: public addresses only, one deadline for
    the whole save, no cookies) and stores it through save_clip, as the
    clipper stores a page. No model is called.

    While Loore reads outside, the request holds no database connection
    (_read_outside), at most one save of an account reads at a time
    (SAVE_LINK_LOCK_KEY: 429 `save_in_progress`), and at most
    saved_links.LINK_READS_AT_ONCE of a process (503 `busy`).

    Body: {url}. Answers save_clip's payload (201 new, 200 already saved,
    with `updated` when the stored text changed) with `text_missing` (the
    saved reference has no text: Loore could not read it, and the person
    can paste the text into it) and, when Loore could not read it,
    `reason`; a session also gets `item`, the reference as the list shows
    it. 400 {error, code} refuses a link (not a link, not a public
    address, ...); 429 for SAVE_LINKS_PER_HOUR and for CLIPS_PER_DAY. A
    clipper token (scope external:write) and the iPhone share sheet's
    token (reference:save, A.171) may call it; they get what /clip gives
    a token.
    """
    from backend.utils import run_locks, saved_links
    data = request.get_json(silent=True) or {}
    try:
        url = saved_links.normalize_link(data.get("url"))
        tweet_id = saved_links.link_tweet_id(url)
        if not tweet_id and len(classify_clip(url)[2]) > (
                saved_links.URL_COLUMN_CHARS):
            raise saved_links.LinkRefused("too_long")
    except saved_links.LinkRefused as e:
        return jsonify({"error": e.message, "code": e.code}), 400

    user = g.api_user
    user_id = user.id
    opened = run_locks.count(SAVE_LINK_COUNT_KEY.format(user_id=user_id), 3600)
    if opened is not None and opened > SAVE_LINKS_PER_HOUR:
        return jsonify({"error": SAVE_LINKS_PER_HOUR_MESSAGE,
                        "code": "too_many_saves"}), 429

    if tweet_id:
        # A tweet the person already holds needs nothing from outside.
        answer, held = _held_tweet(user, url, tweet_id)
        if answer is not None:
            return _save_link_answer(*answer, url)
        if held is not None:
            return _save_link_answer(*_save_tweet(user, url, held), url)

    try:
        with run_locks.single_run(SAVE_LINK_LOCK_KEY.format(user_id=user_id),
                                  SAVE_LINK_LOCK_SECONDS) as mine:
            if not mine:
                return jsonify({"error": SAVE_LINK_RUNNING_MESSAGE,
                                "code": "save_in_progress"}), 429
            with saved_links.read_slot():
                kind, url, found = _read_outside(user, url, tweet_id)
    except saved_links.Busy:
        return jsonify({"error": saved_links.BUSY_MESSAGE,
                        "code": "busy"}), 503
    except saved_links.LinkRefused as e:
        return jsonify({"error": e.message, "code": e.code}), 400

    if kind == "tweet":
        answer, held = _held_tweet(user, url, classify_clip(url)[1])
        if answer is not None:
            return _save_link_answer(*answer, url)
        return _save_link_answer(*_save_tweet(user, url, held or found), url)
    return _save_link_answer(*_save_page(user, url, found), url)


def _save_link_answer(payload, status, reason, url):
    """save_link's answer: save_clip's payload with `text_missing`,
    `reason` and the reference (`item`, for a session). A token's answer
    names the kind of the link (*url*, after its redirects)."""
    if status >= 400:
        return _clip_answer(payload, status, url)
    item = db.session.get(ExternalItem, payload["id"])
    serialized = _serialize_item(item)
    payload["text_missing"] = not (serialized.get("preview") or "").strip()
    if reason:
        payload["reason"] = reason
    payload["item"] = serialized
    return _clip_answer(payload, status, url)


def _read_outside(user, url, tweet_id):
    """Read the link outside Loore with no database connection held: the
    request's transaction ends and its connection goes back to the pool
    first; the user, detached meanwhile (nothing is read from it), is
    attached again after. Returns ("page", url, LinkRead) or ("tweet",
    url, TweetText or None); raises LinkRefused. One deadline
    (saved_links.LINK_SAVE_SECONDS) covers every hop and lookup."""
    from backend.utils import saved_links
    deadline = saved_links.deadline_for_save()
    db.session.commit()
    db.session.close()
    try:
        if tweet_id:
            return ("tweet", url,
                    saved_links.tweet_text(tweet_id, deadline=deadline))
        read = saved_links.read_link(url, deadline=deadline)
        if read.status == "tweet":
            return ("tweet", read.final_url,
                    saved_links.tweet_text(read.tweet_id, deadline=deadline))
        return ("page", url, read)
    finally:
        db.session.add(user)


def _save_page(user, url, read):
    """(payload, status, reason) for a page that was read (or not). A
    page that was read is kept under the address it answered at (a short
    link and its page are one reference); one that was not, under the
    link as pasted, with its title when one was found, else the link."""
    from backend.utils import saved_links
    from backend.utils.web_clip import canonical_url
    key_url = url
    if (read.ok and read.final_url
            and len(canonical_url(read.final_url))
            <= saved_links.URL_COLUMN_CHARS):
        key_url = read.final_url
    # Without a title the stored address stands in for one; a later save
    # that finds the page's title replaces it (_upgrade_clip).
    payload, status = save_clip(
        user, key_url, read.text,
        title=read.title or canonical_url(key_url),
        author=read.author, posted_at=read.page_date)
    return payload, status, (None if read.ok else read.status)


def _held_tweet(user, url, tweet_id):
    """What the person already holds of a tweet: (answer, text). *answer*
    is (payload, status, reason) when the held rows settle the save (a
    tweet saved from a like or the archive is already a reference: no
    second copy; a saved tweet with text answers as saved again); *text*
    is a glean pick's TweetText, which the save keeps in place."""
    from backend.utils import saved_links
    from backend.utils.hidden_rows import reclaim_external_items
    from backend.utils.web_clip import SOURCE_TWITTER_BOOKMARK
    reclaim_external_items(user.id, [tweet_id])
    held = ExternalItem.query.filter(
        ExternalItem.user_id == user.id,
        ExternalItem.external_id == tweet_id,
        ExternalItem.source.in_(TWEET_SOURCES)).all()
    bookmark = next((r for r in held
                     if r.source == SOURCE_TWITTER_BOOKMARK), None)
    other = next((r for r in held
                  if r.is_saved and r.source != SOURCE_TWITTER_BOOKMARK), None)
    if bookmark is None and other is not None:
        return ({
            "created": False, "updated": False, "id": other.id,
            "source": other.source, "title": other.title, "truncated": False,
        }, 200, None), None
    if bookmark is not None and (bookmark.get_content() or "").strip():
        payload, status = save_clip(user, url, "")
        return (payload, status, None), None
    pick = next((r for r in held if r.source == READ_PICK_SOURCE), None)
    if bookmark is None and pick is not None:
        text = (pick.get_content() or "").strip()
        if text:
            return None, saved_links.TweetText(
                text=text, author=pick.author_handle,
                author_name=pick.author_name, posted_at=pick.posted_at,
                via="held")
    return None, None


def _save_tweet(user, url, found):
    """(payload, status, reason) for a tweet: its text from a held row,
    the Community Archive or X's public embed service (*found*), or the
    link alone, titled "Tweet by @handle" (else the link) so its card
    names it. X's paid API is never called."""
    from backend.utils import saved_links
    if found is None:
        payload, status = save_clip(
            user, url, "",
            title=(saved_links.tweet_stand_in_title(url)
                   or classify_clip(url)[2]),
            author=saved_links.handle_from_tweet_url(url))
        return payload, status, REASON_TWEET_UNAVAILABLE
    payload, status = save_clip(
        user, url, found.text, author=found.author,
        posted_at=found.posted_at, author_name=found.author_name)
    return payload, status, None


@external_bp.route("/clip/status", methods=["GET"])
@token_or_login_required(SCOPE_EXTERNAL_WRITE)
def clip_status():
    """Connection check for the extension's options page, which shows the
    username and the number of clipped pages. A request made with a token
    gets that one count; a session gets the count of every source."""
    user = g.api_user
    counts = dict(
        db.session.query(ExternalItem.source, db.func.count())
        .filter(ExternalItem.user_id == user.id, ExternalItem.saved())
        .group_by(ExternalItem.source).all()
    )
    if g.api_token is not None:
        counts = {SOURCE_WEB_CLIP: counts.get(SOURCE_WEB_CLIP, 0)}
    return jsonify({
        "ok": True, "username": user.username, "counts": counts,
        "token_name": g.api_token.name if g.api_token else None,
    }), 200


# ── Personal API tokens ──────────────────────────────────────────────────

def _clipper_available(user):
    """The clipper rides the per-user "External references" switch
    (Account page; on for new accounts while EXTERNAL_REFERENCES_DEFAULT_ON
    is on): no point minting tokens for references Loore would never
    search."""
    return bool(user.external_content_enabled)


def _serialize_token(t):
    return {
        "id": t.id, "name": t.name, "prefix": t.prefix, "scope": t.scope,
        "created_at": iso_utc(t.created_at) if t.created_at else None,
        "last_used_at": iso_utc(t.last_used_at) if t.last_used_at else None,
    }


@external_bp.route("/tokens", methods=["GET"])
@login_required
def list_tokens():
    """The clipper's tokens. The iPhone share sheet's are the app's
    (share_token below) and are not listed here."""
    rows = ApiToken.query.filter_by(
        user_id=current_user.id, revoked_at=None, scope=SCOPE_EXTERNAL_WRITE,
    ).order_by(ApiToken.created_at.desc()).all()
    return jsonify({"tokens": [_serialize_token(t) for t in rows]}), 200


@external_bp.route("/tokens", methods=["POST"])
@login_required
def create_token():
    """Mint a token. The plaintext is returned ONCE, in this response."""
    if not _clipper_available(current_user):
        return jsonify({"error": (
            "Turn on external content under Account first.")}), 403
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "Chrome clipper").strip()[:64]
    active = ApiToken.query.filter_by(
        user_id=current_user.id, revoked_at=None,
        scope=SCOPE_EXTERNAL_WRITE).count()
    if active >= MAX_TOKENS_PER_USER:
        return jsonify({"error": (
            f"You already have {MAX_TOKENS_PER_USER} active tokens; "
            "revoke one first.")}), 400
    plaintext, prefix = generate_api_token()
    row = ApiToken(
        user_id=current_user.id, name=name, prefix=prefix,
        token_hash=hash_token(plaintext), scope=SCOPE_EXTERNAL_WRITE,
    )
    db.session.add(row)
    db.session.commit()
    payload = _serialize_token(row)
    payload["token"] = plaintext
    return jsonify(payload), 201


@external_bp.route("/tokens/<int:token_id>", methods=["DELETE"])
@login_required
def revoke_token(token_id):
    row = ApiToken.query.filter_by(
        id=token_id, user_id=current_user.id).first()
    if row is None:
        return jsonify({"error": "not found"}), 404
    if row.revoked_at is None:
        row.revoked_at = datetime.utcnow()
        db.session.commit()
    return jsonify({"revoked": True, "id": row.id}), 200


# ── Connect the clipper with one press (A.175) ───────────────────────────
# The steps, and why nobody else gets a token this way, are in
# backend/utils/clipper_connect.py.

CONNECT_EXPIRED_MESSAGE = (
    "This connect request has expired or was already used. Press "
    "Connect to Loore in the extension again.")


def _no_store(response, status):
    """An answer that holds a code or a token: never cached."""
    response.headers["Cache-Control"] = "no-store"
    return response, status


def _too_many_tokens():
    return jsonify({"code": "too_many_tokens", "error": (
        f"You already have {MAX_TOKENS_PER_USER} active tokens; revoke "
        "one on the References page first.")}), 400


@external_bp.route("/clipper/connect", methods=["POST"])
@login_required
def clipper_connect():
    """The Connect button on /clipper/connect, pressed by the signed-in
    person: a one-time code for the extension that put ``challenge`` into
    the page. Body {challenge, turn_on_external_references}. External
    references are turned on here only when the body says so, which the
    page sends from the button whose words say it turns them on."""
    from backend.utils import clipper_connect as connect
    from backend.utils import send_limits
    data = request.get_json(silent=True) or {}
    challenge = data.get("challenge")
    if not connect.valid_challenge(challenge):
        return jsonify({"code": "bad_challenge", "error": (
            "This page was not opened by the Loore Clipper. Press Connect "
            "to Loore in the extension.")}), 400
    turn_on = data.get("turn_on_external_references") is True
    if not current_user.external_content_enabled and not turn_on:
        return jsonify({"code": "external_references_off", "error": (
            "The clipper saves pages as external references, which are "
            "off in your account.")}), 403
    # The clipper's cap counts clipper tokens only, as the token card's
    # does (A.171): the iPhone share sheet's have their own.
    if ApiToken.query.filter_by(user_id=current_user.id, revoked_at=None,
                                scope=SCOPE_EXTERNAL_WRITE).count() \
            >= MAX_TOKENS_PER_USER:
        return _too_many_tokens()
    if send_limits.claim("clipper-connect", "account", current_user.id,
                         connect.CONNECT_LIMITS) is None:
        return jsonify({"code": "too_many_connects", "error": (
            "Too many connect requests in the last hour. Please try "
            "again later.")}), 429
    if turn_on:
        current_user.external_content_enabled = True
        # The person's own choice, as on the Account page.
        current_user.external_content_set_at = datetime.utcnow()
    code = connect.issue_code(current_user, challenge)
    db.session.commit()
    return _no_store(jsonify({
        "code": code, "expires_in": connect.CODE_SECONDS,
        "external_content_enabled": True,
    }), 201)


@external_bp.route("/clipper/exchange", methods=["POST"])
def clipper_exchange():
    """The extension trades a code from /clipper/connect, with the
    verifier only it holds, for a clipper token. No session and no
    token: the code and the verifier are the proof. Body {code, verifier,
    replaces?}; ``replaces`` is the extension's earlier token, revoked
    here when Connect made it for the same account, so connecting again
    does not leave the old one in the list. A token the person created on
    the References page and pasted is never revoked here."""
    from backend.models import User
    from backend.utils import clipper_connect as connect
    from backend.utils import send_limits
    from backend.utils.approval import counts_as_approved
    from backend.utils.subscriptions import refuse_not_let_in
    # The request's format is checked before a try is counted: only a
    # JSON body with a well-formed code and verifier counts against the
    # client's limit.
    data = request.get_json(silent=True) if request.is_json else None
    if not (isinstance(data, dict)
            and connect.well_formed(data.get("code"), data.get("verifier"))):
        return _no_store(jsonify({"code": "invalid_code",
                                  "error": CONNECT_EXPIRED_MESSAGE}), 400)
    if send_limits.claim(
            "clipper-exchange", "client",
            send_limits.client_bucket(request.remote_addr),
            connect.EXCHANGE_LIMITS) is None:
        return _no_store(jsonify({"code": "too_many_tries", "error": (
            "Too many tries. Please wait a few minutes and press Connect "
            "to Loore again.")}), 429)
    row = connect.take_code(data.get("code"), data.get("verifier"))
    if row is None:
        return _no_store(jsonify({"code": "invalid_code",
                                  "error": CONNECT_EXPIRED_MESSAGE}), 400)
    # The checks every request with a token gets (resolve_api_token,
    # token_or_login_required), and the one minting a token gets.
    user = db.session.get(User, row.user_id)
    if (user is None or user.deleted_at is not None
            or not counts_as_approved(user)):
        return _no_store(jsonify({"code": "invalid_code",
                                  "error": CONNECT_EXPIRED_MESSAGE}), 400)
    refused = refuse_not_let_in(user)
    if refused is not None:
        return refused
    if not _clipper_available(user):
        return _no_store(jsonify({"code": "external_references_off", "error": (
            "External references are off in your account. Turn them on "
            "and press Connect to Loore again.")}), 403)
    now = datetime.utcnow()
    replaces = data.get("replaces")
    old = None
    if isinstance(replaces, str) and replaces:
        old = ApiToken.query.filter_by(
            user_id=user.id, token_hash=hash_token(replaces),
            scope=SCOPE_EXTERNAL_WRITE, revoked_at=None,
            made_by_connect=True).first()
    active = ApiToken.query.filter_by(user_id=user.id, revoked_at=None,
                                      scope=SCOPE_EXTERNAL_WRITE).count()
    if active - (1 if old else 0) >= MAX_TOKENS_PER_USER:
        return _too_many_tokens()
    if old is not None:
        old.revoked_at = now
    plaintext, prefix = generate_api_token()
    name = connect.token_name(now)
    db.session.add(ApiToken(
        user_id=user.id, name=name, prefix=prefix,
        token_hash=hash_token(plaintext), scope=SCOPE_EXTERNAL_WRITE,
        created_at=now, made_by_connect=True,
    ))
    db.session.commit()
    return _no_store(jsonify({
        "token": plaintext, "username": user.username, "name": name,
    }), 201)


# ── The iPhone share sheet's token (A.171) ───────────────────────────────

# Share-sheet tokens one account may ask for in an hour (heuristic, A.171):
# the app asks once after each sign-in and again only when its share sheet
# found the token refused, so 10 covers signing in and out a few times on
# two phones. Over it: 429, and the app tries again at its next start.
SHARE_TOKENS_PER_HOUR = 10
SHARE_TOKEN_COUNT_KEY = "loore:share_token_count:{user_id}"
SHARE_TOKENS_PER_HOUR_MESSAGE = (
    "Loore made many share-sheet sign-ins for this account in the last "
    "hour. Try again later.")


@external_bp.route("/share-token", methods=["POST"])
@login_required
def share_token():
    """The iPhone app, signed in, asks for its share sheet's token (A.171,
    utils/api_tokens): 201 {token, expires_at}. The token can only save a
    reference (/clip, /save-link) for this account; the plaintext is in
    this answer only, Loore keeps its hash. Session only: no token can ask
    for another. A JSON request, as every action of the apps.

    The token is tied to this sign-in (its id, utils/session_tokens; made
    now for a sign-in from before A.171): signing out here ends it, also
    when the app never kept it.
    """
    from backend.utils import run_locks, session_tokens
    from backend.utils.api_tokens import (
        SHARE_TOKEN_LIFETIME, issue_share_token,
    )
    if not request.is_json:
        return jsonify({"error": "Expected a JSON request."}), 415
    made = run_locks.count(
        SHARE_TOKEN_COUNT_KEY.format(user_id=current_user.id), 3600)
    if made is not None and made > SHARE_TOKENS_PER_HOUR:
        return jsonify({"error": SHARE_TOKENS_PER_HOUR_MESSAGE,
                        "code": "too_many_share_tokens"}), 429
    plaintext, row = issue_share_token(
        current_user, session_tokens.sign_in_id(user=current_user))
    return jsonify({
        "token": plaintext,
        "expires_at": iso_utc(row.created_at + SHARE_TOKEN_LIFETIME),
    }), 201


@external_bp.route("/share-token", methods=["DELETE"])
@login_required
def end_share_token():
    """The app signs out on this iPhone: body {token}, the share sheet's
    token it held, which stops working now when it is this account's.
    {revoked: bool}: false when it was not (already ended, another
    account's, not a share-sheet token). Session only."""
    from backend.utils.api_tokens import revoke_share_token
    if not request.is_json:
        return jsonify({"error": "Expected a JSON request."}), 415
    data = request.get_json(silent=True) or {}
    revoked = revoke_share_token(current_user, data.get("token"))
    return jsonify({"revoked": revoked}), 200
