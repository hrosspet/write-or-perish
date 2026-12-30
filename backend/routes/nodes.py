from flask import Blueprint, request, jsonify, current_app
from flask_login import login_required, current_user
from backend.utils import language_marks
from backend.utils.error_privacy import describe_exception
from backend.models import (
    Node, NodeVersion, UserPrompt, UserProfile, UserTodo,
    UserRecentContext, UserArtifact, Thread,
)
from backend.extensions import db
from backend.utils import send_once
from backend.utils.timefmt import iso_utc
from backend.utils.profile_versions import not_set_internal
from backend.utils.slugs import permalink_for
from backend.utils.cohort import by_loore_fields
from datetime import datetime
import hashlib
import os
import re
# Additional imports for Voice‑Mode functionality
from functools import wraps
from werkzeug.utils import secure_filename
import pathlib
# Privacy utilities
from backend.utils.privacy import (
    validate_privacy_level,
    validate_ai_usage,
    get_default_privacy_settings,
    can_user_access_node,
    can_user_see_node_or_tombstone,
    can_user_view_tombstone,
    can_user_edit_node,
    author_gone,
    owner_hidden,
    is_node_owner,
    speech_allowed,
    speech_refused_message,
    PrivacyLevel,
    AIUsage
)
from backend.utils.quotes import (
    find_quote_ids, get_quote_data, has_quotes,
    find_ext_quote_ids, get_ext_quote_data,
)
from backend.utils.share_guidance import (
    SHARE_GUIDANCE_PLACEHOLDER, render_share_guidance,
)
from backend.utils.external_guidance import (
    EXTERNAL_GUIDANCE_PLACEHOLDER, render_external_guidance,
)
from backend.utils.api_keys import get_openai_chat_key, get_speech_key
from backend.utils.spend import require_spend_headroom
from backend.utils.webm_utils import get_webm_duration
from backend.utils.encryption import encrypt_file, decrypt_file_to_temp
from backend.utils.audio_storage import (
    list_streaming_audio_files, storage_path,
)
from backend.utils.llm_nodes import (
    AIUsageRefused, ReadOnlyModelRefused, ai_usage_refused_response,
    REPLY_IN_PROGRESS_CODE, REPLY_IN_PROGRESS_MESSAGE,
    auto_generate_off_response, auto_generate_refusal,
    create_llm_placeholder, pick_model_for_generation, reply_in_progress,
    read_only_model_refusal, read_only_model_response, resolve_chat_model,
    resolve_read_model, shared_with_others,
)
from backend.utils.interrupted import (
    interrupted_fields, interrupted_of, moved_place, said_only,
)
from backend.utils.placeholders import UserExportValidationError
from backend.utils.thread_size import ThreadTooLong, thread_too_long_response
from backend.utils.recording_limits import (
    FORM_OVERHEAD_BYTES, MAX_STREAMING_CHUNK_BYTES, MAX_UPLOAD_CHUNK_BYTES,
)
from backend.utils.request_size import (
    LONG_TEXT_MAX_BODY_BYTES, UPLOAD_MAX_BODY_BYTES, body_limit,
)

# ---------------------------------------------------------------------------
# Voice‑Mode helpers
# ---------------------------------------------------------------------------


def voice_mode_required(f):
    """Decorator that restricts an endpoint to users who are allowed to access
    Voice‑Mode (see User.has_voice_mode)."""

    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return jsonify({"error": "Authentication required"}), 401

        if not current_user.has_voice_mode:
            return jsonify({"error": "Voice mode not enabled for this account"}), 403

        return f(*args, **kwargs)

    return wrapper


def _own_recording(node):
    """While the Beta's rules apply (#438; payments on, or before the
    payment provider is live), the owner of a node may always play and
    download its original recording, also without Voice mode: an account
    whose subscription ended keeps reading what it said. New speech stays
    behind Voice mode. Off: no exception, as before."""
    from backend.utils.subscriptions import beta_rules_apply
    return bool(beta_rules_apply() and node.user_id == current_user.id
                and (node.audio_original_url or node.streaming_transcription))


QUESTION_NO_AUDIO = "This question has no audio yet."


def _is_signup_question(node):
    """The question an uninvited person's answer thread opens with
    (utils/signup_reflection.is_question_node): its speech is one file
    for everyone. No query unless *node* is a completed reply of Loore's
    under a parent."""
    from backend.utils.signup_reflection import is_question_node
    return is_question_node(node)


def _visible_node(node_id):
    """The node when the current user may see it (the rule GET /<id>
    applies), else None. Callers answer None with _node_not_found(), so a
    node the user cannot see looks the same as one that does not exist.
    Admins get no exception: they see what any other user sees."""
    node = Node.query.get(node_id)
    if node is None or not can_user_access_node(node, current_user.id):
        return None
    return node


def _node_not_found():
    return jsonify({"error": "Node not found"}), 404


# Root folder (can be overridden via env var)
AUDIO_STORAGE_ROOT = pathlib.Path(os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve()
AUDIO_STORAGE_ROOT.mkdir(parents=True, exist_ok=True)

# Allowed extensions and max size (in bytes) - 200 MB.
ALLOWED_EXTENSIONS = {"webm", "wav", "m4a", "mp3", "mp4", "mpeg", "mpga", "ogg", "oga", "flac", "aac"}
MAX_AUDIO_BYTES = 200 * 1024 * 1024  # 200 MB


def _allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _flag(values, key):
    """A yes/no field of a multipart form or a JSON body."""
    v = values.get(key)
    return v is True or str(v).strip().lower() in ("1", "true", "yes")


def _file_digest(file_storage):
    """The SHA-256 of an uploaded file's bytes."""
    digest = hashlib.sha256()
    file_storage.stream.seek(0)
    for part in iter(lambda: file_storage.stream.read(1024 * 1024), b""):
        digest.update(part)
    file_storage.stream.seek(0)
    return digest.hexdigest()


def _upload_reply_options(values, parent_id, ai_usage, privacy_level=None):
    """Parse an audio upload's Text-mode decisions (#342): `agentic` (the
    new thread gets a system node with the textmode prompt, as a typed or
    recorded entry does) and `auto_generate` (an LLM reply once the
    transcript exists; `model` optional). *values* is the multipart form or
    the chunked-upload init JSON.

    Returns (agentic, auto_reply_model, error_response, auto_off). The
    reply model is None when no reply was asked for, and when the upload
    is shared with others (*privacy_level* public or circles): then
    *auto_off* is the AutoGenerateOff the answer reports, and the entry is
    kept without a reply (Peter, 2026-11-12). Both decisions start a new
    thread, so they are refused under a parent; and like /textmode/start
    they need an AI-readable ai_usage.
    """
    agentic = _flag(values, "agentic")
    auto_generate = _flag(values, "auto_generate")
    if not (agentic or auto_generate):
        return False, None, None, None
    if parent_id:
        return False, None, (jsonify({
            "error": "agentic / auto_generate uploads start a new thread",
        }), 400), None
    from backend.utils.privacy import AI_ALLOWED
    if ai_usage not in AI_ALLOWED:
        return False, None, ai_usage_refused_response(), None
    auto_off = (auto_generate_refusal(privacy_level=privacy_level)
                if auto_generate else None)
    if auto_off is not None:
        auto_generate = False
    model_id = None
    if auto_generate:
        model_id = values.get("model") or pick_model_for_generation(
            None, current_user)
        if model_id not in current_app.config["SUPPORTED_MODELS"]:
            return False, None, (jsonify({
                "error": f"Unsupported model: {model_id}",
            }), 400), None
        # A new thread is never a read: a read-only model is refused here,
        # before the upload is stored, not after the transcript.
        refused = read_only_model_refusal(model_id)
        if refused is not None:
            return False, None, read_only_model_response(refused), None
    return agentic, model_id, None, auto_off


def _save_audio_file(file_storage, user_id: int, node_id: int, variant: str,
                     before_encrypt=None) -> str:
    """Save an uploaded (or generated) audio file and return its relative URL
    (under /media) so that the front‑end can stream it.

    variant – either "original" or "tts".  The function ensures that the
    directory structure `user/{user_id}/node/{node_id}/` exists before saving.
    before_encrypt – called with the saved file's path before it is
    encrypted at rest (an upload is measured there).

    The file is written under a random name of its own and reaches its
    final name only once encrypted.
    """
    import uuid
    from backend.utils.encryption import encrypt_file_atomically
    filename = secure_filename(file_storage.filename or f"{variant}")
    ext = filename.rsplit(".", 1)[-1] if "." in filename else "webm"
    target_dir = AUDIO_STORAGE_ROOT / f"user/{user_id}/node/{node_id}"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / f"{variant}.{ext}"
    staged = target_dir / f"{variant}-upload-{uuid.uuid4().hex}.{ext}"
    file_storage.save(staged)
    try:
        if before_encrypt is not None:
            before_encrypt(staged)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    # Encrypt the audio file at rest (URL stored without .enc)
    encrypt_file_atomically(staged, target_path)
    # Produce URL to be consumed externally, routed via /media endpoint.
    # We use the relative path from AUDIO_STORAGE_ROOT for portability.
    rel_path = target_path.relative_to(AUDIO_STORAGE_ROOT)
    return f"/media/{rel_path.as_posix()}"


def _llm_label_fields(node):
    """Circles: the name of an AI reply written in a shared thread
    ("<model> via @<requester>"); nothing for any other node."""
    if node.audience_root_id is None or node.node_type != "llm":
        return {}
    from backend.utils.llm_nodes import llm_label_fields
    return llm_label_fields(node)


nodes_bp = Blueprint("nodes_bp", __name__)


def make_preview(text, length=200):
    return text[:length] + ("..." if len(text) > length else "")


def _order_and_count_children(children_data):
    """Sort serialized children with the largest visible subtree first
    (stable, so ties keep creation order) and return the number of alive
    nodes the viewer sees below the parent: each child that is not a
    tombstone plus that child's own descendant_count. Counting from the
    serialized tree means hidden rows (another user's private reply, a
    pruned tombstone, anything under a hidden node) never reach the
    count, and the walk costs no queries of its own."""
    children_data.sort(key=lambda d: d.get("descendant_count", 0),
                       reverse=True)
    return sum(
        (0 if d.get("deleted") else 1) + d.get("descendant_count", 0)
        for d in children_data
    )


def _prompt_version_number(prompt):
    """Count how many UserPrompt rows with the same user_id and prompt_key
    have created_at <= this prompt's created_at."""
    return UserPrompt.query.filter(
        UserPrompt.user_id == prompt.user_id,
        UserPrompt.prompt_key == prompt.prompt_key,
        UserPrompt.created_at <= prompt.created_at,
    ).count()


def _system_prompt_fields(n, viewer_id):
    """Return system prompt serialization fields for a node, as
    *viewer_id* may see them (see _context_artifact_fields)."""
    prompt = n.get_artifact("prompt")
    if prompt is not None:
        # The read prompts are shown under Glean's name (#435), also on
        # prompt versions saved under the earlier titles.
        from backend.utils.ca_feed import READ_PROMPT_KEYS
        from backend.utils.prompts import PROMPT_DEFAULTS
        title = prompt.title
        if prompt.prompt_key in READ_PROMPT_KEYS:
            title = PROMPT_DEFAULTS[prompt.prompt_key]["title"]
        return {
            "is_system_prompt": True,
            "prompt_title": title,
            "prompt_key": prompt.prompt_key,
            "user_prompt_id": prompt.id,
            "prompt_version_number": _prompt_version_number(prompt),
            "context_artifacts": _context_artifact_fields(n, viewer_id),
        }
    # No linked prompt version. A root whose per-thread edit detached the
    # link keeps its prompt_key stamp: still the session's system prompt
    # (mode badge, Log preview), just with no title/version to show. Its
    # other context artifacts (pinned profile etc.) may still exist too.
    artifacts = _context_artifact_fields(n, viewer_id)
    return {
        "is_system_prompt": n.is_system_prompt,
        "prompt_title": None,
        "prompt_key": n.get_prompt_key(),
        "user_prompt_id": None,
        "prompt_version_number": None,
        "context_artifacts": artifacts if artifacts else None,
    }


def _viewers_own_artifacts(n, viewer_id):
    """Circles: a prompt shared with *viewer_id* in a circle is shown to
    them as a prompt is shown to its owner, rendered for the VIEWER:
    each placeholder its text carries shows the viewer's own latest
    artifact, the one their AI reply in the thread would read (Peter,
    2026-11-11). Where the viewer has no such artifact the key is left
    out and the page shows the placeholder itself. The versions pinned
    on the node are its author's and are never read here. Nothing for
    any other node."""
    if (viewer_id is None or n.privacy_level != "circles"
            or n.audience_root_id is None or not n.is_system_prompt):
        return {}
    from backend.utils.privacy import AI_ALLOWED
    from backend.utils.profile_versions import current_profile_query
    text = n.get_content() or ""
    out = {}
    if "{user_profile}" in text:
        profile = current_profile_query(viewer_id).first()
        if profile is not None and profile.ai_usage in AI_ALLOWED:
            out["profile"] = {"id": profile.id,
                              "content": profile.get_content()}
    if "{user_todo}" in text:
        todo = UserTodo.query.filter_by(user_id=viewer_id).order_by(
            UserTodo.created_at.desc()).first()
        if todo is not None and todo.ai_usage in AI_ALLOWED:
            out["todo"] = {"id": todo.id, "content": todo.get_content()}
    latest = None
    for kind in UserArtifact.INLINE_KINDS:
        if "{user_%s}" % kind not in text:
            continue
        if latest is None:
            latest = UserArtifact.latest_per_kind(viewer_id)
        art = latest.get(kind)
        if (art is not None and art.user_id == viewer_id
                and art.ai_usage in AI_ALLOWED):
            out[kind] = {"id": art.id, "content": art.get_content()}
    if "{user_recent}" in text:
        # The summary of recent writing the reply reads: the latest one
        # made for the viewer's current profile (llm_completion
        # .get_user_recent_content without a pin).
        profile = current_profile_query(viewer_id).filter(
            UserProfile.ai_usage.in_(AI_ALLOWED)).first()
        q = UserRecentContext.query.filter_by(user_id=viewer_id)
        q = (q.filter_by(profile_id=profile.id) if profile is not None
             else q.filter(UserRecentContext.profile_id.is_(None)))
        rc = q.order_by(UserRecentContext.created_at.desc()).first()
        if rc is not None and rc.ai_usage in AI_ALLOWED:
            out["recent"] = {"id": rc.id, "content": rc.get_content()}
    if "{user_recent_raw}" in text:
        # The window of the viewer's own recent writing the reply reads,
        # as dates and a size (no text, as for the owner's own prompt).
        from backend.routes.export_data import get_raw_data_date_range
        earliest, newest, total_tokens = get_raw_data_date_range(viewer_id)
        if earliest and newest:
            out["recent_raw"] = {
                "covers_start": earliest.strftime('%Y-%m-%d'),
                "covers_end": newest.strftime('%Y-%m-%d'),
                "source_tokens": total_tokens,
            }
    return out


def _context_artifact_fields(n, viewer_id):
    """Build a dict of context artifacts attached to a node.

    The pinned personal versions (profile, todo, recent context, memory
    and the other inline artifacts) and the recent-writing range are the
    node owner's, shown to the owner only: a public thread's system
    prompt shows other viewers the prompt, and its placeholders read as
    not available. Each version is also checked to be the viewer's own.
    """
    is_owner = (viewer_id is not None
                and (n.human_owner_id or n.user_id) == viewer_id)
    artifacts = {}
    for row in n.context_artifacts:
        if row.artifact_type != "prompt" and not is_owner:
            continue
        if row.artifact_type == "prompt":
            prompt = UserPrompt.query.get(row.artifact_id)
            if prompt:
                artifacts["prompt"] = {
                    "id": prompt.id,
                    "title": prompt.title,
                    "version_number": _prompt_version_number(prompt),
                    "prompt_key": prompt.prompt_key,
                }
        elif row.artifact_type == "profile":
            profile = UserProfile.query.get(row.artifact_id)
            if profile and profile.user_id == viewer_id:
                artifacts["profile"] = {
                    "id": profile.id,
                    # A large build's windows and groups don't count (#545).
                    "version_number": UserProfile.query.filter(
                        UserProfile.user_id == profile.user_id,
                        UserProfile.created_at <= profile.created_at,
                        not_set_internal(),
                    ).count(),
                    "content": profile.get_content(),
                }
        elif row.artifact_type == "todo":
            todo = UserTodo.query.get(row.artifact_id)
            if todo and todo.user_id == viewer_id:
                artifacts["todo"] = {
                    "id": todo.id,
                    "version_number": UserTodo.query.filter(
                        UserTodo.user_id == todo.user_id,
                        UserTodo.created_at <= todo.created_at,
                    ).count(),
                    "content": todo.get_content(),
                }
        elif row.artifact_type == "recent_context":
            rc = UserRecentContext.query.get(row.artifact_id)
            if rc and rc.user_id == viewer_id:
                artifacts["recent"] = {
                    "id": rc.id,
                    "content": rc.get_content(),
                }
        elif row.artifact_type == "user_artifact":
            # Inline UserArtifact kinds (memory/scratchpad/ai_preferences/
            # intentions — UserArtifact.INLINE_KINDS) each have a
            # {user_<kind>} placeholder in the agentic prompt, so surface the
            # pinned content under the kind key for QuotedContent to resolve.
            # Non-inline kinds reach the model via the artifacts index / tools
            # and have no inline placeholder, so they're skipped here.
            # Deleted versions (#603) are never shown.
            art = UserArtifact.get_live(row.artifact_id)
            if (art and art.kind in UserArtifact.INLINE_KINDS
                    and art.user_id == viewer_id):
                artifacts[art.kind] = {
                    "id": art.id,
                    "version_number": UserArtifact.live().filter(
                        UserArtifact.user_id == art.user_id,
                        UserArtifact.kind == art.kind,
                        UserArtifact.created_at <= art.created_at,
                    ).count(),
                    "content": art.get_content(),
                }
    if not is_owner:
        artifacts.update(_viewers_own_artifacts(n, viewer_id))
    # If this is a system prompt node with {user_recent_raw}, compute
    # the raw data date range (lightweight SQL, no decryption).
    if artifacts.get("prompt"):
        content = n.get_content()
        if SHARE_GUIDANCE_PLACEHOLDER in content:
            # Mirror the LLM-path substitution so the system-prompt view
            # shows what the model actually received: the proposing-shares
            # guidance for owners with sharing enabled, the paragraph on
            # Introductions for those who have them, "" otherwise.
            artifacts["share_guidance"] = {
                "content": render_share_guidance(
                    current_app.config, n.human_owner_id or n.user_id),
            }
        if EXTERNAL_GUIDANCE_PLACEHOLDER in content:
            # Same mirror for the archive-search guidance (#208/#329):
            # the archive paragraph for everyone, plus the saved-references
            # paragraph when the owner's toggle is on.
            artifacts["external_content_guidance"] = {
                "content": render_external_guidance(
                    current_app.config, n.human_owner_id or n.user_id),
            }
        if "{user_recent_raw}" in content and is_owner:
            from backend.routes.export_data import get_raw_data_date_range
            earliest, latest, total_tokens = get_raw_data_date_range(
                n.user_id, created_before=n.created_at,
            )
            if earliest and latest:
                fmt = lambda dt: dt.strftime('%Y-%m-%d')  # noqa: E731
                artifacts["recent_raw"] = {
                    "covers_start": fmt(earliest),
                    "covers_end": fmt(latest),
                    "source_tokens": total_tokens,
                }

    return artifacts if artifacts else None


def _as_parent_user_id(parent):
    """The parent_user_id that *parent*'s children carry: its effective
    owner (the human owner of an AI reply). None when its author deleted
    the account (#269): the placeholder names nobody, by id either."""
    if parent is None or author_gone(parent):
        return None
    return parent.human_owner_id if parent.node_type == "llm" else parent.user_id


def _parent_user_id_of(node):
    """The parent_user_id of a focal node or an ancestor: its own human
    owner for an AI reply, else its parent's author, or None when that
    author deleted the account (#269)."""
    if node.node_type == "llm":
        return node.human_owner_id
    parent = node.parent
    if parent is None or author_gone(parent):
        return None
    return parent.user_id


def _ai_usage_fields(node):
    """A node's AI usage as the editor shows it: Chat at most for an
    entry fetched through the X API or a reply written from such posts,
    even if Train was stored before #689, plus ``train_refused`` on
    those, so the web and the iPhone don't offer Train for them."""
    from backend.utils.privacy import shown_ai_usage_to, train_refused
    # To a reader who is not the owner, None while the owner's account is
    # None (privacy.shown_ai_usage_to); the owner sees their own mark.
    fields = {"ai_usage": shown_ai_usage_to(node)}
    if train_refused(node):
        fields["train_refused"] = True
    return fields


def _children_shown(n, user_id):
    """*n*'s children as a thread view lists them for *user_id*: a
    living prompt entry the viewer may not read is replaced by the nodes
    under it that belong to its owner (Text mode continued inside a
    thread: the prompt entry stays its owner's, the messages under it
    show where it hangs; utils/public_threads). The callers filter the
    result by what the viewer may read, as before. The subtree is
    prefetched by the thread view, so this reads no rows."""
    from backend.utils.public_threads import passes_through
    shown = []
    seen = {n.id}
    pending = list(n.children)
    while pending:
        child = pending.pop(0)
        if child.id in seen:
            continue
        seen.add(child.id)
        if (child.prompt_key and child.deleted_at is None
                and not can_user_access_node(child, user_id)):
            pending.extend(below for below in child.children
                           if passes_through(child, below))
            continue
        shown.append(child)
    return shown


def serialize_node_recursive(n, user_id=None, parent_user_id=None):
    """Recursively serialize a node and its accessible children.

    Soft-deleted nodes the viewer had pre-deletion access to render as
    tombstones (placeholder content + minimal metadata) so threaded
    discussion stays coherent. Soft-deleted nodes the viewer never had
    access to render as inaccessible stubs.

    Args:
        n: Node to serialize
        user_id: User ID to check access for (defaults to current_user.id)
        parent_user_id: user_id of `n`'s parent — threaded down so the
            frontend can compute "is this LLM node mine?" without an
            N+1 lazy-load via `n.parent.user_id`. The caller at the
            focal-node entry point passes the focal's effective owner.

    Returns:
        dict: Serialized node — full content / tombstone / inaccessible —
              including children that pass the same filter.
    """
    from backend.utils.serialization import serialize_node_status

    if user_id is None:
        user_id = current_user.id if current_user.is_authenticated else None

    status = serialize_node_status(n, user_id)
    if status is not None and status.get("inaccessible"):
        # Privacy-blocked or no-pre-access fallback. Don't recurse — the
        # viewer has no business seeing the subtree's structure either.
        return status

    # Tombstones still recurse: soft-deleted ancestors may have live
    # other-user replies below them. Children list keeps the same filter.
    def _child_visible(child):
        if can_user_access_node(child, user_id):
            return True
        if child.deleted_at is None and not owner_hidden(child):
            return False
        s = serialize_node_status(child, user_id)
        return s is not None and not s.get("inaccessible")

    visible_children = [c for c in _children_shown(n, user_id)
                        if _child_visible(c)]
    # Mirror the focal serializer's parent_user_id derivation (nodes.py
    # ~line 822) so the frontend's ownedByMe check works the same way
    # at every depth.
    n_as_parent_user_id = _as_parent_user_id(n)
    children_data = [
        serialized for serialized in (
            serialize_node_recursive(
                child, user_id, parent_user_id=n_as_parent_user_id,
            )
            for child in visible_children
        ) if serialized is not None
    ]
    descendant_count = _order_and_count_children(children_data)

    if status is not None:
        # Tombstone — content already omitted by serialize_node_status.
        # A tombstone only earns its place by anchoring LIVING descendants;
        # with nothing visible underneath it's pruned entirely (returns
        # None, filtered by the caller) instead of littering the thread.
        if not children_data:
            return None
        return {
            **status,
            "child_count": len(children_data),
            "descendant_count": descendant_count,
            "children": children_data,
        }

    data = {
        "id": n.id,
        "content": n.get_content(),
        **interrupted_fields(n, user_id),
        "node_type": n.node_type,
        # Children as rendered: pruned tombstones dropped out above.
        "child_count": len(children_data),
        "created_at": iso_utc(n.created_at),
        "updated_at": iso_utc(n.updated_at),
        "username": n.user.username if n.user else "Unknown",
        "llm_model": n.llm_model,
        **_llm_label_fields(n),
        **by_loore_fields(n),
        "origin": n.origin,
        # So the page can tell a failed or cancelled reply from one that
        # answers its parent (#416): only the latter hides LLM Response.
        "llm_task_status": n.llm_task_status,
        "descendant_count": descendant_count,
        "user_id": n.user_id,
        "parent_user_id": parent_user_id,
        "children": children_data,
        # Generated-TTS flag — drives the "regenerate audio?" edit prompt
        # (#66). Needed here too because Edit can be launched from a
        # child/list node, not just the focal one.
        "has_tts": bool(n.audio_tts_url),
        # Edit launched from a non-focal node seeds NodeForm with these;
        # omitting them makes the form fall back to the user's defaults
        # AND persist those defaults on save, silently rewriting the
        # node's real settings.
        "privacy_level": n.privacy_level,
        **_ai_usage_fields(n),
    }
    data.update(_system_prompt_fields(n, user_id))
    return data


def approximate_token_count(text):
    return max(1, len(text.split()))


# ---------------------------------------------------------------------------
# Create a new node (supports both text & voice uploads)
# ---------------------------------------------------------------------------


@nodes_bp.route("/", methods=["POST"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES, form=UPLOAD_MAX_BODY_BYTES)
@login_required
def create_node():
    """Create a new node.

    Two usage modes:
    1. JSON body     – `{ content, parent_id? }` (existing behaviour)
    2. multipart/form – Field `audio_file` containing a WebM / m4a / wav file.
       Optional field: `parent_id`.
    A `node_type` in either is ignored: the node is the user's ("user").

    When an audio file is provided the server stores it and returns the node
    immediately.  Transcription (to populate `content`) is handled
    asynchronously (not implemented here – out of scope for MVP & unit tests).
    """

    if request.content_type and request.content_type.startswith("multipart"):
        # ------------------------------------------------------------------
        # Voice‑Mode upload path
        # ------------------------------------------------------------------
        # The file is checked first, at every press of Send.
        if "audio_file" not in request.files:
            return jsonify({"error": "Field 'audio_file' is required"}), 400

        file = request.files["audio_file"]

        if file.filename == "":
            return jsonify({"error": "No selected file"}), 400
        if not _allowed_file(file.filename):
            return jsonify({"error": "Unsupported file type"}), 415

        # File size validation – some WSGI servers expose content_length.
        content_length = request.content_length or 0
        if content_length > MAX_AUDIO_BYTES:
            return jsonify({"error": "File too large"}), 413

        # Send pressed again after a lost answer (utils/send_once): the
        # entry is there already.
        send_key, saved = send_once.begin(
            request.form, place=request.form.get("parent_id"),
            agentic=_flag(request.form, "agentic"),
            content=["file", file.filename.rsplit(".", 1)[1].lower(),
                     _file_digest(file)]
            if request.form.get("send_key") else None)
        if saved is not None:
            return _upload_saved_before(saved, file, send_key)

        # A capped user cannot start an upload (#341); the text path
        # below stays open. The frontend checks before the file picker
        # opens, but its flag can be stale within a session.
        from backend.utils.spend import spend_cap_response, user_is_capped
        if user_is_capped(current_user):
            return spend_cap_response(current_user)
        # Payments on (#438): no transcription without the paid set.
        from backend.utils.subscriptions import refuse_billed_call
        refused = refuse_billed_call(current_user, "transcribe")
        if refused is not None:
            return refused

        # Other uploads of the account still wait for their transcript
        # (utils/recording_limits).
        from backend.utils.recording_limits import too_many_uploads_response
        too_many = too_many_uploads_response(current_user.id)
        if too_many is not None:
            return too_many

        parent_id = request.form.get("parent_id")
        # What a client creates is its own writing: "llm" and "link"
        # nodes are made by the server (create_llm_placeholder, the /link
        # route), whatever node_type a request names.
        node_type = "user"

        # Get privacy settings from form data (with defaults)
        privacy_level = request.form.get("privacy_level", PrivacyLevel.PRIVATE)
        ai_usage = request.form.get("ai_usage", AIUsage.NONE)

        # Validate privacy settings
        if not validate_privacy_level(privacy_level):
            return jsonify({"error": f"Invalid privacy_level: {privacy_level}"}), 400
        if not validate_ai_usage(ai_usage):
            return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400
        # No AI means no AI (#665): an entry set to None is never sent to
        # be transcribed. Refused before the file is stored.
        from backend.utils.recording_ai_usage import recording_refused_response
        refused = recording_refused_response(ai_usage, current_user)
        if refused is not None:
            return refused

        # Race A guard: lock parent and reject if soft-deleted.
        from backend.utils.node_deletion import assert_parent_alive
        err = assert_parent_alive(parent_id)
        if err is not None:
            return err
        # A day's public replies under other people's posts.
        from backend.utils.public_reply_limits import public_reply_refusal
        err = public_reply_refusal(current_user.id, parent_id, privacy_level)
        if err is not None:
            return err

        # A reply under someone else's public node is public (#228) — see
        # the text path.
        if parent_id:
            parent = Node.query.get(parent_id)
            from backend.utils.public_reply_limits import (
                public_reply_required_refusal)
            err = public_reply_required_refusal(
                current_user.id, parent, privacy_level)
            if err is not None:
                return err
            # A shared thread has one audience, and someone else's is
            # never made public: the same check as the text path.
            from backend.utils import circles as cz
            refused = cz.new_reply_refusal(parent, privacy_level,
                                           current_user)
            if refused is not None:
                return refused

        agentic, auto_reply_model, err, auto_off = _upload_reply_options(
            request.form, parent_id, ai_usage, privacy_level)
        if err is not None:
            return err
        system_node = None
        if agentic:
            from backend.utils.session_helpers import create_agentic_root
            from backend.utils.glean import stamp_glean_entry
            system_node = create_agentic_root(
                current_user.id, "textmode", privacy_level, ai_usage)
            # Started from the Glean card (#435).
            stamp_glean_entry(system_node, current_user,
                              request.form.get("entry"))

        # Placeholder content until transcription is ready.
        placeholder_text = "[Voice note – transcription pending]"
        from backend.utils.tokens import approximate_token_count as _atc2

        node = Node(
            user_id=current_user.id,
            human_owner_id=current_user.id,
            parent_id=system_node.id if system_node else parent_id,
            node_type=node_type,
            transcription_status='pending',  # Set initial status
            upload_activity_at=datetime.utcnow(),
            privacy_level=privacy_level,
            ai_usage=ai_usage,
            token_count=_atc2(placeholder_text),
            send_key=send_key,
        )
        if parent_id and system_node is None:
            from backend.utils import circles as cz
            # A reply into a shared thread joins its audience (the
            # explicit act: nothing joins by being created under one).
            cz.join_reply(node, Node.query.get(parent_id), current_user.id)
        node.set_content(placeholder_text)
        # Counted again under the account's lock right before the insert
        # (utils/recording_limits).
        from backend.utils.recording_limits import upload_start_refusal
        refused = upload_start_refusal(current_user.id)
        if refused is not None:
            return refused
        db.session.add(node)
        db.session.commit()  # Need node.id for the file path.

        response = _transcribe_upload(node, file, auto_reply_model, send_key)
        if system_node is not None:
            response["conversation_id"] = system_node.id
        if auto_off is not None:
            response.update(llm_error=auto_off.message,
                            llm_error_code=auto_off.code)
        return jsonify(response), 201

    # ------------------------------------------------------------------
    # Text upload path (original behaviour)
    # ------------------------------------------------------------------
    data = request.get_json() or {}
    content = data.get("content")
    if not content:
        return jsonify({"error": "Content is required"}), 400
    parent_id = data.get("parent_id")  # May be None for a root node.
    # What a client creates is its own writing: "llm" and "link"
    # nodes are made by the server (create_llm_placeholder, the /link
    # route), whatever node_type a request names.
    node_type = "user"
    # Links between nodes go through POST /<id>/link, which checks the
    # linked node; this route sets none.

    # Send pressed again after a lost answer (utils/send_once): the entry
    # is there already.
    send_key, saved = send_once.begin(**send_once.typed(data))
    if saved is not None:
        from backend.utils.node_split import split_chain_parts
        return _created_entry(saved, split_chain_parts(saved))

    # Get privacy settings from request data (with defaults)
    privacy_level = data.get("privacy_level", PrivacyLevel.PRIVATE)
    ai_usage = data.get("ai_usage", AIUsage.NONE)

    # Validate privacy settings
    if not validate_privacy_level(privacy_level):
        return jsonify({"error": f"Invalid privacy_level: {privacy_level}"}), 400
    if not validate_ai_usage(ai_usage):
        return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400

    # Race A guard: lock parent and reject if soft-deleted.
    from backend.utils.node_deletion import assert_parent_alive
    err = assert_parent_alive(parent_id)
    if err is not None:
        return err
    # A day's public replies under other people's posts.
    from backend.utils.public_reply_limits import public_reply_refusal
    err = public_reply_refusal(current_user.id, parent_id, privacy_level)
    if err is not None:
        return err

    # A reply under someone else's public node must itself be public
    # (#228) — private interaction with other people's public content goes
    # through quoting it in your own threads instead. The frontend shows a
    # consent dialog before sending; this is the structural backstop.
    # Under a public node of the user's own the reply takes the level the
    # form sent (Peter, 2026-11-24), as in POST /textmode/from-node.
    if parent_id:
        parent = Node.query.get(parent_id)
        from backend.utils.public_reply_limits import (
            public_reply_required_refusal)
        err = public_reply_required_refusal(
            current_user.id, parent, privacy_level)
        if err is not None:
            return err
        # A shared thread has one audience (Circles): a reply under a
        # shared node is "circles" and is read by exactly the people the
        # entry is shared with. The app names them before sending.
        # In someone else's shared thread, wherever the parent sits in it,
        # never Everyone (new_node_thread_refusal; apply_requested_sharing
        # below holds the saved node to the same rule).
        from backend.utils import circles as cz
        refused = cz.new_reply_refusal(parent, privacy_level, current_user)
        if refused is not None:
            return refused

    # A public entry quotes only public nodes (Peter, 2026-11-12).
    if privacy_level == PrivacyLevel.PUBLIC:
        from backend.utils.publish_quotes import publish_refusal
        refusal = publish_refusal(content, current_user.id)
        if refusal is not None:
            return refusal

    # Content above the per-node cap is auto-split into a serial chain
    # of nodes (first segment keeps this node's id). A single oversized
    # node stalls chunked profile generation — see utils/node_split.py.
    from backend.utils.node_split import split_text_at_cap, split_node_into_chain
    segments = split_text_at_cap(content)
    first_content = segments[0]

    # Calculate token count before encryption
    from backend.utils.tokens import approximate_token_count as _atc
    token_count = _atc(first_content)

    node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=parent_id,
        node_type=node_type,
        token_count=token_count,
        privacy_level=privacy_level,
        ai_usage=ai_usage,
        send_key=send_key,
    )
    if parent_id:
        from backend.utils import circles as cz
        # A reply into a shared thread joins its audience (the explicit
        # act: nothing joins by being created under a shared node).
        cz.join_reply(node, Node.query.get(parent_id), current_user.id)
    node.set_content(first_content)
    # Public ROOTS get a human-readable permalink slug at birth (#228) —
    # the share pipeline does this at publish; this covers direct
    # craft-mode public roots.
    if privacy_level == PrivacyLevel.PUBLIC and parent_id is None:
        from backend.utils.slugs import generate_unique_public_slug
        node.public_slug = generate_unique_public_slug(
            current_user.id, first_content)
    db.session.add(node)
    db.session.flush()

    # Circles: the audience sent with a new entry. Refused before
    # anything is committed (a name nobody has, nobody in the audience).
    from backend.utils import circles as cz
    try:
        cz.apply_requested_sharing(node, current_user, data, creating=True)
    except cz.AudienceError as e:
        db.session.rollback()
        return e.response()
    # A new entry shared with a circle (with the discussion leading up to
    # it when that is shared too), or a reply that joined a shared thread,
    # quotes only nodes all its readers can read (Peter, 2026-11-12, as
    # for a public entry above). Nothing is saved.
    if node.privacy_level == PrivacyLevel.CIRCLES:
        refusal = _circle_quote_refusal(
            node, current_user.id, content, None, set(),
            old_path_ids=set() if data.get("share_path") else None)
        if refusal is not None:
            db.session.rollback()
            return refusal

    parts = split_node_into_chain(node, segments=segments)

    # Attach context artifacts for any placeholders in the content
    from backend.utils.context_artifacts import sync_context_artifacts
    sync_context_artifacts(node.id, current_user.id, first_content)
    for part in parts:
        sync_context_artifacts(part.id, current_user.id, part.get_content())

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({"error": "DB error creating node"}), 500
    return _created_entry(node, parts)


def _upload_saved_before(node, file, send_key):
    """The answer for an uploaded file whose entry an earlier request of
    the same press of Send saved (utils/send_once): what that request
    still had to do is done now, with the entry's settings as they are."""
    _, auto_reply_model, refused, auto_off = _upload_reply_options(
        request.form, request.form.get("parent_id"), node.ai_usage,
        node.privacy_level)
    root_id = send_once.agentic_root_id(node, request.form.get("parent_id"))
    response = _transcribe_upload(
        node, file, None if refused else auto_reply_model, send_key)
    if root_id is not None:
        response["conversation_id"] = root_id
    if auto_off is not None:
        response.update(llm_error=auto_off.message,
                        llm_error_code=auto_off.code)
    return jsonify(response), 201


def _transcribe_upload(node, file, auto_reply_model, send_key):
    """Store an uploaded *file* with its saved entry *node* and hand it to
    the transcription. Returns the route's answer. A step that an earlier
    request of the same press of Send did is not done again."""
    # Save the audio file now that we know node.id; measured before it
    # is encrypted: its seconds count toward the account's usage at a
    # start until its cost is recorded
    # (utils/recording_limits.pending_audio_seconds).
    from backend.utils.circles import audience_set_fields
    from backend.utils.recording_limits import finalized_upload_seconds
    send_once.hold(send_key)
    if node.audio_original_url is None:
        waiting = []
        url = _save_audio_file(
            file, current_user.id, node.id, "original",
            before_encrypt=lambda path: waiting.append(
                finalized_upload_seconds(path)))
        node.audio_original_url = url
        node.audio_mime_type = file.mimetype
        node.audio_pending_seconds = waiting[0] if waiting else None
        db.session.add(node)
        db.session.commit()
        send_once.hold(send_key)

    # -- Enqueue async transcription task
    api_key = get_openai_chat_key(current_app.config)
    if api_key and node.transcription_task_id is None:
        from backend.tasks.transcription import transcribe_audio

        # Derive local file path from the stored URL
        rel_path = node.audio_original_url.replace("/media/", "")
        local_path = str(AUDIO_STORAGE_ROOT / rel_path)

        # Enqueue task. The reply model is passed only when a reply was
        # asked for, so a plain upload is safe during a deploy. An upload
        # that asks for a reply in the ~3 s between the gunicorn reload
        # and the Celery restart can still reach an old worker, which
        # fails the transcription on the unknown kwarg (accepted, #347).
        task = transcribe_audio.delay(
            node.id, local_path, file.filename,
            **({"auto_reply_model": auto_reply_model}
               if auto_reply_model else {}))

        # Store task ID
        node.transcription_task_id = task.id
        db.session.commit()

        current_app.logger.info(f"Enqueued transcription task {task.id} for node {node.id}")

    return {
        "id": node.id,
        "audio_original_url": node.audio_original_url,
        "content": node.content,
        "node_type": node.node_type,
        "created_at": iso_utc(node.created_at),
        "transcription_status": node.transcription_status,
        "transcription_task_id": node.transcription_task_id,
        **audience_set_fields(node),
    }


def _created_entry(node, parts):
    """The answer for a text entry saved as *node* and, above the
    per-entry cap, the further *parts* under it."""
    from backend.utils.circles import audience_set_fields
    return jsonify({
        "id": node.id,
        "content": node.get_content(),
        "node_type": node.node_type,
        "parent_id": node.parent_id,
        "linked_node_id": node.linked_node_id,
        "created_at": iso_utc(node.created_at),
        "username": current_user.username,
        "privacy_level": node.privacy_level,
        "permalink": permalink_for(node),
        "ai_usage": node.ai_usage,
        **audience_set_fields(node),
        "split_into": 1 + len(parts),
        "tip_id": parts[-1].id if parts else node.id
    }), 201


def _thread_write_refusal(node, user):
    """Circles: why *user* may not change what the people of someone
    else's shared thread read of *node*, a node of theirs written into it
    (circles.thread_write_refusal), as an AudienceError, or None."""
    from backend.utils import circles as cz
    from backend.utils.privacy import pointers_may_exist
    if not pointers_may_exist():
        return None
    source = cz.thread_source(node)
    if source is None or not source.is_someone_elses(user.id):
        return None
    return cz.thread_write_refusal(source, user)


def _shared_path_ids(node, user_id):
    """Circles: the ids of the nodes of the discussion leading up to
    *node* that are shared with it now (circles.share_thread_path), for
    the quote check of a save that sends ``share_path``. Empty while no
    node can carry a thread pointer, or when *node* is not shared."""
    from backend.utils import circles as cz
    from backend.utils.privacy import pointers_may_exist
    if not pointers_may_exist() or not cz.is_shared_entry(node):
        return set()
    return {n.id for n in cz.thread_path(node, user_id)
            if n.privacy_level == "circles" and n.audience_root_id == node.id}


def _access_as_set(node, user_id):
    """Everything an edit can set about who and what may read *node*, as
    it stands now, to compare before and after a Save that comes from a
    form opened on an older text (update_node)."""
    from backend.utils import circles as cz
    from backend.utils.privacy import pointers_may_exist
    on = pointers_may_exist()
    return {
        "level": node.privacy_level,
        "ai_usage": node.ai_usage,
        "entry": node.audience_root_id,
        "chosen": cz.chosen_readers(node.id) if on else None,
        "above": _shared_path_ids(node, user_id) if on else set(),
        "only_thread": node.circle_loore_reads,
    }


def _circle_quote_refusal(node, user_id, new_text, old_text, old_readers,
                          shared_along=(), old_path_ids=None):
    """Circles: the 409 answer when this save shares a node with a circle
    audience while it quotes a node one of those people cannot read
    (publish_quotes.circle_share_refusal), else None. Called after the
    save is applied and before it is committed. Checked: *node* (its
    quotes new to *new_text* against all its readers, the ones it had
    against the readers it gains over *old_readers*); the discussion
    leading up to it when ``share_path`` was sent (*old_path_ids*: those
    of its nodes shared with it before, None when not sent); and the
    replies an "apply to my replies" change carried along
    (*shared_along*): one newly read by this audience against all its
    readers, one it already read (node_settings marks what each was
    before, ``settings_before``) against the readers it gains."""
    from backend.utils import circles as cz
    from backend.utils.publish_quotes import circle_share_refusal
    changes = []
    if node.privacy_level == "circles":
        changes.append((node, new_text, old_readers, old_text))
        if old_path_ids is not None and cz.is_shared_entry(node):
            path = [above for above in cz.thread_path(node, user_id)
                    if above.deleted_at is None
                    and above.privacy_level == "circles"
                    and above.audience_root_id == node.id]
            # The path's keys are unwrapped together first, so the reads
            # below make no key call one after another.
            from backend.utils.encryption import prefetch_deks
            prefetch_deks(above.content for above in path)
            for above in path:
                text = above.get_content()
                if above.id in old_path_ids:
                    changes.append((above, text, old_readers, text))
                else:
                    changes.append((above, text, set(), None))
    from backend.utils.publish_quotes import circle_readers
    for n in shared_along:
        if n is node or n.privacy_level != "circles":
            continue
        text = n.get_content()
        level, pointer = getattr(n, "settings_before", (None, None))
        if level == "circles" and pointer == n.audience_root_id:
            # Already read by this audience: only the readers it gains.
            before = (old_readers if pointer == node.audience_root_id
                      else circle_readers(n))
            changes.append((n, text, before, text))
        else:
            changes.append((n, text, set(), None))
    return circle_share_refusal(changes, user_id)


# Who may read an entry, narrowest first: a setting later in either list
# lets more people (privacy) or more AI use (AI usage) read it.
_PRIVACY_REACH = ("private", "circles", "public")
_AI_USAGE_REACH = ("none", "chat", "train")


def _widens_access(node, data):
    """Whether the edit request *data* sets the privacy or the AI usage of
    *node* to one that lets more people or AI read it than now (#799
    review: a form opened on an older text may narrow access to the
    newer one, but not widen it)."""
    def wider(levels, new, old):
        return (new in levels and old in levels
                and levels.index(new) > levels.index(old))
    return (wider(_PRIVACY_REACH, data.get("privacy_level"),
                  node.privacy_level)
            or wider(_AI_USAGE_REACH, data.get("ai_usage"), node.ai_usage))


# Update (edit) a node. (The node's prior content is saved in NodeVersion.)
@nodes_bp.route("/<int:node_id>", methods=["PUT"])
@login_required
def update_node(node_id):
    node = Node.query.get_or_404(node_id)

    # Check authorization: owner OR LLM requester (parent node owner)
    if not can_user_edit_node(node):
        return jsonify({"error": "Not authorized"}), 403
    # Circles: an AI reply asked for in someone else's shared thread is
    # open to its owner exactly while the thread is; while it is closed
    # to them it is not theirs to change either (as GET /<id> answers).
    from backend.utils.privacy import answer_open_to_owner, is_others_thread_answer
    if (is_others_thread_answer(node)
            and not answer_open_to_owner(node, current_user.id)):
        return _node_not_found()
    data = request.get_json()
    new_content = data.get("content")
    if new_content is None:
        return jsonify({"error": "Content required for update"}), 400

    # A checklist tick or row "+" (#795) and the edit form's Save name the
    # text the page or the form was opened on: saved only while that is
    # still the entry's text, so a page left open never puts its older
    # text over a newer edit. The row is locked first, so two such saves
    # from two tabs can't both pass the check. A Save whose text is the
    # one it was opened on (only privacy or AI usage changed) has no text
    # of its own to save: the entry keeps its text, whatever it is now.
    # The text is the one people see, unless the form was opened on the one
    # with language marks (raw_content): then they are the person's to
    # change. Otherwise those outside the change stay (a tick, a phone app
    # that doesn't know them).
    from backend.utils.content_base import (
        base_content_of, content_changed_response)
    base_content, bad_base = base_content_of(data)
    if bad_base is not None:
        return bad_base
    # The form was opened on an older text than the entry's (#799).
    stale_base = False
    # The text is already the one being saved: Save pressed again after a
    # lost answer (#1008).
    saved_already = False
    if base_content is not None:
        node = Node.query.filter_by(id=node.id).populate_existing() \
            .with_for_update().one()
    stored = node.get_raw_content()
    if base_content is not None:
        with_marks = (stored, language_marks.visible(stored))
        stale_base = base_content not in with_marks
        # It goes on only where nothing is left to change (below), so it
        # never sets back what the author changed since the first press.
        saved_already = stale_base and new_content in with_marks
        if stale_base and (
                not (saved_already or new_content == base_content)
                or _widens_access(node, data)):
            # A text made on an older version, or a setting that lets more
            # people or AI read a text the form never showed (#799
            # review): nothing is saved.
            db.session.rollback()
            return content_changed_response()
        if saved_already or new_content == base_content:
            new_content = stored if stored is not None else new_content

    # Edits don't auto-split (re-parenting children mid-edit would be
    # surprising); above-cap content is rejected and the UI guides the
    # user to split into separate entries instead.
    from backend.utils.node_split import (
        MARKED_CHAR_CAP, NODE_CHAR_CAP, too_long)
    refused = too_long(new_content)
    if not refused:
        new_content = language_marks.edited(stored, new_content, base_content)
        refused = too_long(new_content)
    if refused:
        return jsonify({
            "error": (
                f"Content exceeds the {NODE_CHAR_CAP:,}-character "
                f"per-entry limit ({MARKED_CHAR_CAP:,} with its language "
                f"marks). Please split it into multiple entries."
            ),
            "char_cap": NODE_CHAR_CAP,
        }), 422

    # A read prompt's text is Glean's (#435): only an admin may change it,
    # here as on the Prompts page. Settings-only edits stay open.
    from backend.utils.ca_feed import READ_PROMPT_KEYS
    if (node.get_prompt_key() in READ_PROMPT_KEYS
            and getattr(current_user, "is_admin", False) is not True
            and (new_content or "").strip() != (stored or "").strip()):
        return jsonify({"error": "This prompt can't be changed."}), 403

    old_privacy, old_ai_usage = node.privacy_level, node.ai_usage
    # Circles: who read the node before this edit, for the quote check
    # below (a quote it already had is checked against the readers it
    # gains). Nothing is read while no node can carry a thread pointer.
    from backend.utils.privacy import pointers_may_exist
    from backend.utils.publish_quotes import circle_readers
    old_readers = (circle_readers(node)
                   if old_privacy == "circles" and pointers_may_exist()
                   else set())
    old_path_ids = (_shared_path_ids(node, current_user.id)
                    if data.get("share_path") else None)
    access_before = (_access_as_set(node, current_user.id)
                     if stale_base else None)
    # Handle privacy settings updates (optional)
    if "privacy_level" in data:
        privacy_level = data["privacy_level"]
        if not validate_privacy_level(privacy_level):
            return jsonify({"error": f"Invalid privacy_level: {privacy_level}"}), 400
        # A review account's entries stay private (utils/review_account;
        # every flush keeps them so whatever route set it).
        from backend.utils.review_account import (
            is_test_account, refused_response)
        if privacy_level != "private" and is_test_account(current_user):
            return refused_response("public")
        # An AI reply is shared by its owner once it is written, after
        # they have read it (Peter, 2026-11-12): not while it is.
        if (shared_with_others(privacy_level=privacy_level)
                and privacy_level != node.privacy_level
                and reply_in_progress(node)):
            return jsonify({
                "error": REPLY_IN_PROGRESS_MESSAGE,
                "code": REPLY_IN_PROGRESS_CODE,
            }), 409
        # Becoming public in someone else's thread counts as a public
        # reply there.
        if privacy_level == "public" and node.privacy_level != "public":
            from backend.utils.public_reply_limits import (
                public_reply_refusal)
            err = public_reply_refusal(
                current_user.id, node.parent_id, privacy_level)
            if err is not None:
                return err
        node.set_privacy_level(privacy_level)
        # Auto-unpin if node is made private
        if privacy_level == "private" and node.pinned_at is not None:
            node.pinned_at = None
            node.pinned_by = None
        # Circles: the audience that goes with the level (who reads the
        # entry, a reply joining its thread's audience, an entry taken
        # back). Refused before anything else of the edit is written.
        from backend.utils import circles as cz
        try:
            cz.apply_requested_sharing(
                node, current_user, data, old_privacy=old_privacy)
        except cz.AudienceError as e:
            db.session.rollback()
            return e.response()
        # Circles, with #799: a form opened on an older text may not
        # widen who reads the newer one. At the same level "circles", an
        # audience that gains a reader widens it, as a wider level does
        # (_widens_access), and so do the discussion leading up to the
        # entry and more for Loore to read than this thread. Nothing is
        # saved.
        if stale_base and node.privacy_level == "circles" and (
                circle_readers(node) - old_readers - {current_user.id}
                or (_shared_path_ids(node, current_user.id)
                    - access_before["above"])
                or (access_before["only_thread"]
                    and not node.circle_loore_reads)):
            db.session.rollback()
            return content_changed_response()

    if "ai_usage" in data:
        ai_usage = data["ai_usage"]
        if not validate_ai_usage(ai_usage):
            return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400
        # An entry fetched through the X API is never at Train (#689). A
        # form opened on an entry stored at Train before that rule sends
        # the stored value back with a text edit: the edit is saved and
        # the entry takes Chat, what the training licence reads anyway.
        # The same for a reply written from another person's writing in a
        # shared thread (Circles, CIRCLE_INPUT) or from an errand's pages
        # (WEB_INPUT), each with its own text.
        from backend.utils.privacy import (
            never_train, train_refused_code, train_refused_message,
        )
        if ai_usage == "train" and never_train(node):
            if node.ai_usage != "train":
                return jsonify({
                    "error": train_refused_message(node),
                    "code": train_refused_code(node),
                }), 400
            ai_usage = "chat"
        # A read's nodes quote other people's public tweets, which Loore
        # has no licence to train on (see ca_feed.FEED_AI_USAGE).
        if ai_usage == "train":
            from backend.utils.ca_feed import is_feed_node
            if is_feed_node(node):
                return jsonify({
                    "error": "A Community Archive read cannot be used for "
                             "training: it quotes other people's tweets.",
                }), 400
        node.ai_usage = ai_usage

    # Settings that actually changed here are the only ones a requested
    # cascade carries to the user's replies: a reply keeps its own privacy
    # when only AI usage was changed on this node, and vice versa.
    privacy_changed = "privacy_level" in data and node.privacy_level != old_privacy
    # A changed audience counts as a privacy change for the cascade: the
    # user's replies below a newly shared entry can join its audience.
    audience_changed = "privacy_level" in data and (
        "circle_ids" in data or "circle_usernames" in data)
    ai_usage_changed = "ai_usage" in data and node.ai_usage != old_ai_usage

    # Resolved text BEFORE any artifact change: for a system node this is
    # the pinned prompt's content, which is also what the editor showed.
    old_content = node.get_raw_content()
    # A settings-only edit (privacy / AI usage; text untouched) must not
    # detach the prompt: the editor round-trips the resolved prompt text,
    # so treating it as "new content" copied the whole agentic prompt into
    # the node verbatim and the Log then previewed the prompt instead of
    # the conversation.
    content_changed = (new_content or "").strip() != (old_content or "").strip()
    # Circles: new text in a node written into someone else's shared
    # thread reaches the thread's people only while its writer reads the
    # thread (a change of its level is checked with the audience above).
    if (content_changed and "privacy_level" not in data
            and node.privacy_level == "circles"):
        refused = _thread_write_refusal(node, current_user)
        if refused is not None:
            db.session.rollback()
            return refused.response()

    # If this node has a prompt artifact and detach_prompt is requested
    # (and the text actually changed), remove the artifact so the edited
    # content takes effect.
    if data.get("detach_prompt") and content_changed:
        from backend.models import NodeContextArtifact
        # Keep the session kind: the reference goes, but tools, proposal
        # parsing and mode notes are gated on the prompt key
        # (_is_agentic_prompt / ancestors_have_prompt), which lives in
        # node.prompt_key. Roots attached before that column existed get
        # stamped now, from the row being removed.
        if not node.prompt_key:
            linked = node.get_artifact("prompt")
            if linked is not None:
                node.prompt_key = linked.prompt_key
        NodeContextArtifact.query.filter_by(
            node_id=node.id, artifact_type="prompt"
        ).delete()

    if content_changed:
        # Sync context artifacts to match placeholders in new content.
        # Only placeholders the old text had and the new one lacks lose
        # their pins: a tool read's pin on an AI reply stays (#786).
        from backend.utils.context_artifacts import sync_context_artifacts
        sync_context_artifacts(node.id, node.user_id, new_content,
                               old_content=old_content)

        # Save the current version before update.
        version = NodeVersion(node_id=node.id)
        version.set_content(old_content)
        db.session.add(version)

    # Editing the text makes any generated TTS audio stale. Rather than
    # silently dropping it, the frontend asks the user whether to keep or
    # regenerate and only sends regenerate_tts=true when they choose to
    # regenerate — at which point we clear audio_tts_url + the per-chunk
    # rows so fresh audio is generated on the next request (#66). Original
    # voice recordings (audio_original_url) are never touched.
    if data.get("regenerate_tts") and new_content != old_content:
        from backend.utils.audio_storage import clear_tts_artifacts
        clear_tts_artifacts(node)

    if content_changed:
        node.set_content(new_content)
        # Keep the stored information-content measure in sync with the
        # edited text — chunk windowing and update gates sum this column.
        from backend.utils.tokens import approximate_token_count as _atc_upd
        node.token_count = _atc_upd(new_content)
        # The :::share blocks saved from this node, and an AI proposal's
        # pending share, follow the edited text (utils/share).
        from backend.utils.share import sync_share_state_after_edit
        shown_before = language_marks.visible(old_content)
        shown_now = language_marks.visible(new_content)
        sync_share_state_after_edit(node, shown_before, shown_now)
        # The place where the person spoke over the answer moves with the
        # text before it.
        if node.heard_chars is not None:
            node.heard_chars = moved_place(
                node.heard_chars, shown_before or "", shown_now or "")

    # Optional cascade, chosen in the edit dialog when the node has replies:
    # the same privacy / AI-usage change applied to every alive reply below
    # it that the user may edit (own nodes, LLM nodes they are the human
    # owner of). Other users' replies are untouched.
    cascaded = []
    kept_from_train = []
    if data.get("apply_to_descendants") and (
            privacy_changed or ai_usage_changed or audience_changed):
        from backend.utils.node_settings import apply_settings_to_descendants
        cascaded = apply_settings_to_descendants(
            node, current_user.id,
            privacy_level=(node.privacy_level
                           if privacy_changed or audience_changed else None),
            ai_usage=node.ai_usage if ai_usage_changed else None,
            audience_from=node if "privacy_level" in data else None,
            kept_from_train=kept_from_train,
        )
    # Save pressed again finds everything as the first press left it, or
    # the author has changed since who or what reads the entry or the
    # discussion above it: that stays, and nothing is saved. Nor does a
    # form opened on an older text change who reads a reply below the
    # entry, unless it closes it. Both came with Circles: where nothing
    # can be shared with a circle, #799 and #1008 alone decide.
    if stale_base and pointers_may_exist() and (
            saved_already
            and _access_as_set(node, current_user.id) != access_before
            or any(n.privacy_level != "private"
                   and n.settings_before != (n.privacy_level,
                                             n.audience_root_id)
                   for n in cascaded)):
        db.session.rollback()
        return content_changed_response()

    # A public node quotes only public nodes (Peter, 2026-11-12): a node
    # made public here, with the replies it carries along, and new quotes
    # in a public node's edited text. Nothing is saved when one quotes a
    # node that is not public; the answer names it.
    if node.privacy_level == "public" and (privacy_changed or content_changed):
        from backend.utils.publish_quotes import publish_refusal
        from backend.utils.quotes import find_quote_ids
        made_public = []
        if privacy_changed:
            made_public = [node] + [n for n in cascaded
                                    if n.privacy_level == "public"]
        becoming = {n.id for n in made_public}
        refusal = None
        if made_public:
            refusal = publish_refusal(
                [new_content if n is node else n.get_content()
                 for n in made_public],
                current_user.id, becoming_public=becoming)
        if refusal is None and not privacy_changed:
            # An edit of a public node: the quotes it already had stay
            # as they are (nodes published before this rule).
            refusal = publish_refusal(
                new_content, current_user.id, becoming_public=becoming,
                skip_ids=find_quote_ids(
                    language_marks.visible(old_content or "")))
        if refusal is not None:
            db.session.rollback()
            return refusal
    # Circles, the same rule for the people a node is shared with (Peter,
    # 2026-11-12): a node shared with a circle audience here (the entry,
    # the discussion leading up to it, the replies carried along, a reply
    # or an AI reply put back in its thread) never quotes a node one of
    # its readers cannot read; nor does new text in a shared node.
    shared_along = cascaded if (privacy_changed or audience_changed) else []
    if node.privacy_level == "circles" or any(
            n.privacy_level == "circles" for n in shared_along):
        refusal = _circle_quote_refusal(
            node, current_user.id, new_content, old_content, old_readers,
            shared_along, old_path_ids)
        if refusal is not None:
            db.session.rollback()
            return refusal
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": "DB error updating node"}), 500
    if ai_usage_changed:
        # A text made from it that others read allows no more than it.
        from backend.utils.share_looks import entries_changed
        entries_changed(current_user.id)

    # Public pages are cached server-side; an edit (or a privacy flip in
    # either direction) must reach the open web immediately.
    if (node.public_slug or node.privacy_level == "public"
            or "privacy_level" in data):
        from backend.utils.public_cache import invalidate_for_node
        invalidate_for_node(node)
        # That already covers the thread-root pages every cascaded reply
        # lives under; add the replies' own id URLs.
        if cascaded and privacy_changed:
            from backend.utils.public_cache import invalidate
            invalidate(*[f"/node/{n.id}" for n in cascaded])

    # Own fields only. The UI merges these into the node it already holds
    # (or refetches the focal node when it edited an ancestor/child), so
    # re-serializing the whole thread here was pure waste: one full
    # subtree walk and a KMS unwrap per descendant on every save.
    own_fields = _focal_own_fields(node, current_user.id)
    if "ai_usage" in data:
        # What a reply under it starts with from now on, as GET answers it:
        # a reply form that is open on the page follows. Also when nothing
        # changed here: the page may still hold the AI usage from before a
        # change made elsewhere.
        from backend.utils.draft_settings import reply_start_ai_usage
        own_fields["reply_ai_usage"] = reply_start_ai_usage(node, current_user)
    body = {
        "message": "Node updated",
        "node": own_fields,
        "descendants_updated": len(cascaded),
    }
    if kept_from_train:
        # Replies fetched through the X API stayed off Train (#689), or
        # replies written from an errand's pages; the clients say so with
        # this text. Replies written from another person's writing in a
        # shared thread (Circles) stayed too: their own count and text,
        # which today's clients do not show.
        from backend.utils.privacy import (
            CIRCLE_INPUT, CIRCLE_TRAIN_REFUSED_MESSAGE, train_refused,
            train_refused_message, unlicensed_input)
        said = [n for n in kept_from_train
                if unlicensed_input(n) != CIRCLE_INPUT]
        circle_kept = len(kept_from_train) - len(said)
        if said:
            body["kept_from_train"] = len(said)
            body["kept_from_train_message"] = train_refused_message(next(
                (n for n in said if train_refused(n)), said[0]))
        if circle_kept:
            body["kept_from_train_circle"] = circle_kept
            body["kept_from_train_circle_message"] = (
                CIRCLE_TRAIN_REFUSED_MESSAGE)
    return jsonify(body), 200

@nodes_bp.route("/<int:node_id>/audience", methods=["GET"])
@login_required
def get_node_audience(node_id):
    """Circles: who reads a node, for the edit form (the thread page gets
    the same with the node itself). ``audience`` as on GET /<id>;
    ``thread_audience`` when the node sits under a shared node, whose
    people would read it if it were "circles" (a reply taken back)."""
    from backend.utils import circles as cz
    node = _visible_node(node_id)
    if node is None or not cz.circles_enabled(current_user):
        return _node_not_found()
    thread = cz.parent_shared_entry(node)
    # The discussion leading up to the node, for its author: the share
    # step asks whether to share it too (off by default).
    own = is_node_owner(node, current_user.id)
    path = (cz.thread_path(node, current_user.id)
            if own and thread is None else [])
    return jsonify({
        "thread_path": ({"count": len(path),
                         "shared": cz.path_is_shared(node, path)}
                        if path else None),
        "audience": cz.audience_for_viewer(node, current_user.id),
        "thread_audience": (cz.audience_for_viewer(thread, current_user.id)
                            if thread is not None else None),
        # The share step says that readers can play the entry's original
        # recording, also after its text is edited (Peter, 2026-11-23:
        # "keep & say so"). For its owner only.
        "has_recording": bool(own and (node.audio_original_url
                                       or node.streaming_transcription)),
        # An AI reply: what Loore wrote it with that the people it is
        # shared with cannot read, in one sentence for its owner
        # (circles.written_with_line). None for any other node.
        "written_with": cz.written_with_line(node) if own else None,
    }), 200


@nodes_bp.route("/<int:node_id>/audience", methods=["PUT"])
@login_required
def set_node_audience(node_id):
    """Circles: share an entry of the user's own with circles and/or
    people named for it (``circle_ids``, ``circle_usernames``), replacing
    its audience; ``circle_reads_only_thread`` sets whether Loore reads
    only this thread (circles.LOORE_READS_THREAD). The second step for entries created on a path that
    carries no audience (a recording, an upload, a Text-mode start):
    until it lands such an entry is "circles" with nobody chosen, which
    reads as private. The parts of a long entry go with it; an AI reply
    made when the entry was written does not, unless
    ``apply_to_descendants`` asks for the user's replies below it too.
    Editing an entry's audience otherwise goes through PUT /<id>.

    ``if_unset``: the form shares only an entry nobody has been chosen for
    yet, and changes nothing otherwise (``already_set``). Two forms can
    hold the same entry (docs/SEND-ONCE.md), and its author may have taken
    it back before the second one's request comes."""
    from backend.utils import circles as cz
    node = Node.query.get(node_id)
    from backend.utils.privacy import answer_open_to_owner, is_others_thread_answer
    if (node is None or node.deleted_at is not None
            or not cz.circles_enabled(current_user)
            or not can_user_edit_node(node, current_user.id)
            or (is_others_thread_answer(node)
                and not answer_open_to_owner(node, current_user.id))):
        return _node_not_found()
    data = request.get_json(silent=True) or {}
    if data.get("if_unset"):
        from backend.utils.node_deletion import lock_node
        node = lock_node(node_id)
        if node is None or node.deleted_at is not None:
            db.session.rollback()
            return _node_not_found()
        if cz.audience_set(node):
            db.session.rollback()
            return jsonify({"id": node_id, "already_set": True}), 200
    old_privacy = node.privacy_level
    # An AI reply is shared by its owner once it is written, after they
    # have read it (Peter, 2026-11-12): not while it is.
    if old_privacy != "circles" and reply_in_progress(node):
        return jsonify({
            "error": REPLY_IN_PROGRESS_MESSAGE,
            "code": REPLY_IN_PROGRESS_CODE,
        }), 409
    from backend.utils.publish_quotes import circle_readers
    old_readers = circle_readers(node) if old_privacy == "circles" else set()
    old_path_ids = (_shared_path_ids(node, current_user.id)
                    if data.get("share_path") else None)
    try:
        node.set_privacy_level("circles")
        cz.apply_requested_sharing(node, current_user, {
            "circle_ids": data.get("circle_ids") or [],
            "circle_usernames": data.get("circle_usernames") or [],
            # The names the form started with (circles.names_not_taken_off).
            "circle_usernames_from": data.get("circle_usernames_from"),
            **{key: data[key] for key in (
                "share_path", "circle_reads_only_thread") if key in data},
        }, old_privacy=old_privacy)
    except cz.AudienceError as e:
        db.session.rollback()
        return e.response()
    cascaded = []
    if data.get("apply_to_descendants"):
        from backend.utils.node_settings import apply_settings_to_descendants
        cascaded = apply_settings_to_descendants(
            node, current_user.id, privacy_level="circles",
            audience_from=node)
    # Its text, the discussion shared with it and the replies carried
    # along quote only nodes all its readers can read (Peter,
    # 2026-11-12). Nothing is shared otherwise; the entry stays as it
    # was.
    text = node.get_content()
    refusal = _circle_quote_refusal(
        node, current_user.id, text, text, old_readers, cascaded,
        old_path_ids)
    if refusal is not None:
        db.session.rollback()
        return refusal
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return jsonify({"error": "DB error sharing the entry"}), 500
    if old_privacy == "public" or node.public_slug:
        from backend.utils.public_cache import invalidate_for_node
        invalidate_for_node(node)
    return jsonify({
        "id": node.id,
        "privacy_level": node.privacy_level,
        "audience": cz.audience_for_viewer(node, current_user.id),
    }), 200


# Retrieve a node with its full content (the highlighted node) plus previews of its children.
_ARTIFACT_MODELS = {
    "prompt": UserPrompt,
    "profile": UserProfile,
    "todo": UserTodo,
    "recent_context": UserRecentContext,
    "user_artifact": UserArtifact,
}


def _render_set_ciphertexts(nodes):
    """Every encrypted blob that serializing *nodes* will decrypt: the
    nodes' own content plus the context artifacts pinned to them.

    Also hands each node its ``context_artifacts`` rows and pulls the
    artifacts themselves into the identity map in bulk, so the per-node
    ``.query.get()`` calls in _context_artifact_fields become free.
    """
    from sqlalchemy.orm.attributes import set_committed_value
    from backend.models import NodeContextArtifact
    texts = [n.content for n in nodes]
    rows_by_node = {n.id: [] for n in nodes}
    ids = list(rows_by_node)
    for start in range(0, len(ids), 900):
        for row in NodeContextArtifact.query.filter(
                NodeContextArtifact.node_id.in_(ids[start:start + 900])).all():
            rows_by_node[row.node_id].append(row)
    wanted = {}
    for n in nodes:
        rows = rows_by_node[n.id]
        set_committed_value(n, "context_artifacts", rows)
        for row in rows:
            wanted.setdefault(row.artifact_type, set()).add(row.artifact_id)
    for artifact_type, artifact_ids in wanted.items():
        model = _ARTIFACT_MODELS.get(artifact_type)
        if model is not None:
            # A deleted artifact version (#603) is loaded (the lookup
            # that skips it stays free) but never decrypted.
            texts.extend(
                a.content for a in
                model.query.filter(model.id.in_(list(artifact_ids))).all()
                if getattr(a, "deleted_at", None) is None
            )
    return texts


def _focal_own_fields(node, viewer_id):
    """The focal node's own serialized fields — everything GET /nodes/<id>
    returns except the tree (ancestors, children, child_count). Shared
    with PUT, whose response used to re-run the whole GET (subtree walk,
    every descendant decrypted) only for the UI to keep the node's own
    fields and refetch the rest. *viewer_id* is the user the response is
    for: fields that belong to the node's owner alone go to them only."""
    raw = node.get_raw_content()
    data = {
        "id": node.id,
        "content": language_marks.visible(raw),
        # What the edit window opens, for who may edit the entry: the text
        # with its language marks (utils/language_marks). None when it has
        # none, and for anyone else.
        "raw_content": raw if (raw != language_marks.visible(raw)
                               and can_user_edit_node(node)) else None,
        # An answer the person spoke over: what was said, and the rest.
        # Null for any other: the page merges an edit's answer into the
        # entry it holds, and an edit can end this.
        "interrupted": interrupted_of(node, viewer_id),
        "node_type": node.node_type,
        "created_at": iso_utc(node.created_at),
        "updated_at": iso_utc(node.updated_at),
        "permalink": permalink_for(node),
        "user": {
            "id": node.user.id,
            "username": node.user.username,
        },
        # Include human owner ID for LLM nodes (so frontend can check edit/delete permission)
        "parent_user_id": _parent_user_id_of(node),
        # Privacy settings
        "privacy_level": node.privacy_level,
        **_ai_usage_fields(node),
        # Pin-to-profile
        "pinned_at": iso_utc(node.pinned_at),
        "llm_model": node.llm_model,
        **_llm_label_fields(node),
        # A message Loore prepared (a first reflection's first message):
        # labelled Loore's, its stored model unchanged.
        **by_loore_fields(node),
        "origin": node.origin,
        "llm_task_status": node.llm_task_status,
        # An audio upload is a placeholder until transcription finishes;
        # the page offers no reply to it before then (#416).
        "transcription_status": node.transcription_status,
        "has_original_audio": bool(node.audio_original_url or node.streaming_transcription),
        # Whether this node has GENERATED TTS audio (distinct from an
        # original voice recording). Drives the "regenerate audio?" edit
        # prompt (#66).
        "has_tts": bool(node.audio_tts_url),
    }
    # Why a reply failed or was cancelled, for its owner only, as on the
    # llm-status poll: the thread page says it under a failed gleaning
    # instead of the placeholder text (#435), and under a cancelled read's
    # text whenever the owner opens it, not only to a page that was
    # polling when the read was withdrawn.
    if (node.llm_task_status in ("failed", "cancelled")
            and node.llm_task_error and is_node_owner(node, viewer_id)):
        data["llm_task_error"] = node.llm_task_error
    # The reply's text so far while it is generated (#367): a reload
    # mid-generation shows it at once; the llm-stream SSE takes over.
    if node.llm_task_status in ("pending", "processing") \
            and node.streaming_content:
        data["streaming_content"] = node.get_streaming_content()
    # Include tool call metadata for LLM nodes: in full for the reply's
    # owner, each action's name and outcome for anyone else.
    if node.tool_calls_meta_stored:
        from backend.utils.tool_meta import tool_calls_meta_for
        visible = tool_calls_meta_for(node, viewer_id)
        # A reply whose only entry was the app marker reads as a node
        # with no tool calls: no key, as before the marker existed.
        if visible:
            data["tool_calls_meta"] = visible
        # A Community Archive feed reply carries picks (see FeedPick), as
        # does a control sample rendered through the same list; the
        # count is looked up only for nodes marked as either.
        if any(isinstance(m, dict) and m.get("name") in ("_batch", "_feed_sample")
               for m in data.get("tool_calls_meta") or []):
            from backend.models import FeedPick
            data["feed_picks_count"] = FeedPick.query.filter_by(
                node_id=node.id, kind="read").count()
    data.update(_system_prompt_fields(node, current_user.id))
    # Circles: who reads this node (the banner, the icon's list, the
    # reply dialog). Only for the author and the readers of a shared
    # thread; people by name, never a circle's name.
    if node.privacy_level == "circles" and node.audience_root_id is not None:
        from backend.utils import circles as cz
        if cz.circles_enabled_for(viewer_id):
            audience = cz.audience_for_viewer(node, viewer_id)
            if audience is not None:
                # The viewer's own artifacts an AI reply here would read
                # (the dialog before the reply names them).
                # ai_reads_key: what the viewer agrees to in that
                # dialog; sent back with the request for the reply.
                # ai_reads_older_default: the prompt is an older version
                # of Loore's own default (the dialog says so).
                # Only under the viewer's own node: nobody asks for an
                # AI reply under someone else's (the public rule, Peter
                # 2026-11-12), so nothing is read for one.
                if is_node_owner(node, viewer_id):
                    audience.update(cz.ai_reply_reads_info(node, viewer_id))
                else:
                    audience.update(ai_reads=[], ai_reads_key="",
                                    ai_reads_older_default=False)
                data["audience"] = audience
    # Circles: the viewer's own node that only they read, written in
    # someone else's shared thread (an AI reply kept to Only me, a reply
    # taken back). A reply under it is Only me: the server refuses
    # Everyone and another audience there (circles.apply_requested_
    # sharing), so the reply form offers Only me alone.
    if (node.privacy_level == "private" and viewer_id is not None
            and (node.human_owner_id or node.user_id) == viewer_id):
        from backend.utils import circles as cz
        if cz.circles_enabled_for(viewer_id):
            source = cz.thread_source(node)
            elsewhere = (source is not None
                         and source.is_someone_elses(viewer_id))
            if elsewhere:
                data["reply_only_private"] = True
            # An AI reply the viewer asks for under such a node (or under
            # their Only-me node in their own shared thread) is an Only-me
            # reply in that thread: what it reads of their data and the
            # key the request must carry (the dialog's private variant).
            if node.audience_root_id is not None or elsewhere:
                entry = cz.reply_thread_entry(node, viewer_id)
                if entry is not None:
                    data["thread_ai_reads"] = {
                        "entry_id": entry.id,
                        **cz.ai_reply_reads_info(node, viewer_id)}
    # A Community Archive read reply: the thread page shows what the read
    # covered (the window, from the pinned render) and offers to read
    # the day again. Focal node only — two small lookups. The window goes
    # to the reply's owner only: its counts are taken after the owner's
    # read tweets were left out (`excluded` is how many; the tweet and
    # account counts are what remained), so they are the owner's read
    # state. Another viewer of the reply gets it without the window.
    if node.node_type == "llm" or node.llm_model:
        from backend.utils.ca_feed import is_read_reply, read_window_fields
        if is_read_reply(node):
            data["read_reply"] = True
            if (node.human_owner_id or node.user_id) == viewer_id:
                data["read_window"] = read_window_fields(node.feed_render)
                data["glean_source"] = "people"
        elif (node.human_owner_id or node.user_id) == viewer_id:
            # A news or World risks glean's reply (NEWS_GLEAN_V1): what it
            # read, for the owner only (the counts follow their seen
            # items), and which source it gleaned ("Glean again" repeats
            # it).
            from backend.utils.news_glean import news_window_fields
            render = getattr(node, "news_render", None)
            window = news_window_fields(render)
            if window is not None:
                if render.source == "world_risks":
                    from backend.utils.world_risks import (
                        world_risks_window_fields)
                    data["world_risks_window"] = world_risks_window_fields(
                        render)
                    data["glean_source"] = "world_risks"
                else:
                    data["news_window"] = window
                    data["glean_source"] = "news"
    return data


def _recommendation_fields(rec, item, counted):
    """The per-recommendation marks a quote bubble or pick shows (#352):
    `feedback` becomes the verdict that counts for this recommendation
    (see utils/reference_log), `feedback_shared` says it was given
    elsewhere (a parallel read), and `rated_before` carries the verdict
    the model could already see when it chose, for the "You rated this …"
    line beside an empty control.

    Owner only, like the rest (both callers send it to the reply's owner
    alone). A gleaning's pick (kind 'read') also carries the verdict on
    Loore's intro to the tweet (`intro_verdict`, #502), and
    `recommendation_kind` tells the card it is one: the card then shows
    the pick's own pair under it instead of the tweet's in its footer."""
    from backend.utils.reference_log import PICK_KINDS, rated_before
    out = counted.get(rec.id)
    before = rated_before(rec, item)
    return {
        "feedback": out.verdict if out else item.feedback,
        "feedback_shared": bool(out and out.verdict_shared),
        "rated_before": ({"feedback": before["verdict"],
                          "at": iso_utc(before["at"])} if before else None),
        "recommendation_id": rec.id,
        "recommendation_kind": rec.kind,
        # A news glean's pick ('news') has an intro too.
        "intro_verdict": rec.intro_verdict if rec.kind in PICK_KINDS else None,
    }


@nodes_bp.route("/<int:node_id>/feed-picks", methods=["GET"])
@login_required
def get_feed_picks(node_id):
    """The tweets a Community Archive feed reply named, in the model's
    order, each with the saved reference it became (full text, read
    mark, verdict) and what the model claimed about it. Owner only."""
    from backend.models import FeedPick
    from backend.routes.external import _serialize_item
    node = Node.query.get_or_404(node_id)
    owner_id = node.human_owner_id or node.user_id
    if owner_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    from backend.utils.reference_log import outcomes
    from backend.utils.reference_log import PICK_KINDS
    rows = (FeedPick.query.filter(FeedPick.node_id == node.id,
                                  FeedPick.kind.in_(PICK_KINDS))
            .order_by(FeedPick.rank.asc()).all())
    counted = outcomes(rows)
    picks = []
    for row in rows:
        item = _serialize_item(row.item)
        item["content"] = row.item.get_content() or ""
        # The verdict that counts for THIS pick (#352): its own, or one
        # given on the same tweet in a parallel read — not merely the
        # tweet's latest, which a later quote may have set.
        item.update(_recommendation_fields(row, row.item, counted))
        picks.append({
            "rank": row.rank,
            "relevance": row.relevance,
            "recommended": bool(row.recommended),
            "picked_by": row.picked_by,
            "why": row.get_why(),
            "item": item,
        })
    return jsonify({"node_id": node.id, "picks": picks})


@nodes_bp.route("/<int:node_id>/feed-picks/read", methods=["POST"])
@login_required
def mark_feed_picks_read(node_id):
    """Mark every tweet this feed reply named as read (the list's "Mark
    all as read"). Idempotent: an already-read item keeps its read_at.
    Returns {item_id: read_at} for the whole list."""
    from backend.models import FeedPick
    node = Node.query.get_or_404(node_id)
    owner_id = node.human_owner_id or node.user_id
    if owner_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    from backend.utils.reference_log import ACTION_READ, record_action
    now = datetime.utcnow()
    read_at = {}
    from backend.utils.reference_log import PICK_KINDS
    for row in FeedPick.query.filter(FeedPick.node_id == node.id,
                                     FeedPick.kind.in_(PICK_KINDS)).all():
        if row.item.read_at is None:
            record_action(row.item, ACTION_READ, node_id=node.id, at=now)
            row.item.read_at = now
        read_at[row.item.id] = iso_utc(row.item.read_at)
    db.session.commit()
    return jsonify({"node_id": node.id, "read_at": read_at})


PICK_VERDICT_VALUES = ("good", "bad")


@nodes_bp.route("/<int:node_id>/feed-picks/<int:item_id>/verdict",
                methods=["POST"])
@login_required
def set_pick_verdict(node_id, item_id):
    """The verdicts on one pick of a gleaning (#502, option B, Peter
    2026-10-14): on Loore's intro to the tweet and on the tweet itself,
    each 'good', 'bad' or null (unrated). Body: {"intro": ..., "tweet":
    ...}; a key left out leaves that part as it is, so the pick-level tap
    sets both in one request and a part's tap sends only its own.

    The tweet's verdict is the reference's verdict, stored and counted as
    from POST /external/items/<id>/feedback (ExternalItem.feedback, a
    ReferenceAction logged against this gleaning, which marks the tweet
    read). The intro's verdict is the pick row's (FeedPick.intro_verdict):
    its value and time only, never the intro's text. It does not mark the
    tweet read: it judges what Loore wrote about the tweet.

    Owner only, on a live gleaning of theirs; 404 for a pick the gleaning
    does not have (or one hidden by a waiting deletion)."""
    from backend.models import ExternalItem, FeedPick
    from backend.routes.external import apply_item_feedback
    from backend.utils.reference_log import PICK_KINDS
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()
    if (node.human_owner_id or node.user_id) != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    # A gleaning's pick, of tweets or (NEWS_GLEAN_V1) of news: the body's
    # "tweet" key is the picked item's own verdict either way.
    pick = FeedPick.query.filter(
        FeedPick.node_id == node.id, FeedPick.external_item_id == item_id,
        FeedPick.kind.in_(PICK_KINDS),
        FeedPick.user_id == current_user.id).first()
    item = (ExternalItem.query.filter_by(id=item_id, user_id=current_user.id)
            .first() if pick is not None else None)
    if pick is None or item is None:
        return jsonify({"error": "not found"}), 404
    data = request.get_json(silent=True) or {}
    parts = [k for k in ("intro", "tweet") if k in data]
    if not parts:
        return jsonify({"error": "give 'intro' and/or 'tweet'"}), 400
    for k in parts:
        if data[k] is not None and data[k] not in PICK_VERDICT_VALUES:
            return jsonify({
                "error": f"{k} must be 'good', 'bad' or null"}), 400
    if "intro" in data:
        pick.intro_verdict = data["intro"]
        pick.intro_verdict_at = datetime.utcnow() if data["intro"] else None
    if "tweet" in data:
        apply_item_feedback(item, data["tweet"], node_id=node.id)
    db.session.commit()
    # The marks as the card shows them: `feedback` is the tweet verdict
    # that counts for this pick (#352), as resolve-quotes sends it.
    from backend.utils.reference_log import outcomes
    answer = {
        "node_id": node.id,
        "item_id": item.id,
        "read_at": iso_utc(item.read_at) if item.read_at else None,
    }
    answer.update(_recommendation_fields(pick, item, outcomes([pick])))
    return jsonify(answer), 200


@nodes_bp.route("/<int:node_id>", methods=["GET"])
@login_required
def get_node(node_id):
    node = Node.query.get(node_id)
    if node is None:
        return jsonify({"error": "Node not found"}), 404

    # Soft-deleted nodes 404 even for the owner (§10: direct URL never
    # serves a tombstone, only ancestor breadcrumbs do). The structural
    # tombstone lives in serialize_node_recursive / the ancestors loop —
    # not here at the highlighted-node entry point.
    if node.deleted_at is not None:
        return jsonify({"error": "Node not found"}), 404

    # A node the viewer cannot see is indistinguishable from one that does
    # not exist: same status, same body. A 403 here would confirm that a
    # private id is taken (the SSR /node/<id> shell and the in-text link
    # titles already collapse the two).
    if not can_user_access_node(node, current_user.id):
        return jsonify({"error": "Node not found"}), 404

    # Know the whole render set before touching any content: the ancestor
    # chain (one PK lookup per level) and the full subtree (one query per
    # level via prefetch_children instead of a lazy `children` load per
    # node). Then unwrap every DEK the serializers below will need in one
    # concurrent batch — a cold open used to pay ~80 ms of KMS latency per
    # node, in sequence, and a leaf of a 120-deep thread has 120 ancestors.
    from backend.routes.export_data import prefetch_children
    from backend.utils.encryption import prefetch_deks
    ancestor_nodes = []
    current = node.parent
    while current:
        ancestor_nodes.append(current)
        current = current.parent
    prefetch_children([node])
    render_set = list(ancestor_nodes)
    stack = [node]
    while stack:
        n = stack.pop()
        render_set.append(n)
        stack.extend(n.children)
    # Ancestors' child counts cover only the children this viewer can
    # access (one grouped COUNT), not every child row.
    from backend.utils.thread_tree import visible_child_counts
    ancestor_child_counts = visible_child_counts(
        [a.id for a in ancestor_nodes], current_user.id)
    from backend.utils.tool_record import sealed_parts
    # The focal node's tool record goes to its owner in full.
    prefetch_deks(_render_set_ciphertexts(render_set)
                  + (sealed_parts([node])
                     if is_node_owner(node, current_user.id) else []))

    # Build ancestors. Soft-deleted ancestors the viewer had pre-deletion
    # access to render as tombstones — without this the breadcrumb chain
    # would silently skip them and hide the structural fact that something
    # was once there. Privacy-blocked ancestors (and deletions the viewer
    # never had access to) are omitted entirely.
    from backend.utils.serialization import serialize_node_status
    from backend.utils.ca_feed import READ_PROMPT_KEYS
    from backend.utils.placeholders import CA_TWEETS_PATTERN
    ancestors = []
    # A read prompt above this node (by key, or by the {ca_tweets}
    # placeholder in a PoC-era prompt's copied text): the thread page's
    # Read button then reads further instead of attaching a prompt —
    # the same test routes/read.py applies (ca_feed.in_read_thread),
    # taken here from content the loop decrypts anyway.
    read_prompt_above = False
    tombstone_below = False
    # The chain node just below hangs under a prompt entry the viewer may
    # not read, and is shown in its place (utils/public_threads): it is
    # a child of this ancestor in the breadcrumb, though not in the count.
    from backend.utils.public_threads import passes_through
    prompt_below = False
    chain_below = node
    for current in ancestor_nodes:
        status = serialize_node_status(current, current_user.id)
        # The count above skips deleted children, but the chain child just
        # below, when it is a tombstone in this breadcrumb, is visible.
        child_count = (ancestor_child_counts.get(current.id, 0)
                       + (1 if tombstone_below or prompt_below else 0))
        tombstone_below = bool(status and status.get("deleted"))
        prompt_below = bool(status and status.get("inaccessible")
                            and passes_through(current, chain_below))
        chain_below = current
        if status is None:  # alive + accessible
            ancestor_content = current.get_content()
            if not read_prompt_above and (
                    current.get_prompt_key() in READ_PROMPT_KEYS
                    or CA_TWEETS_PATTERN.search(ancestor_content or "")):
                read_prompt_above = True
            # Mirror the focal serializer's parent_user_id derivation
            # (nodes.py:822) so the frontend's ownedByMe check works on
            # ancestors. The walk already has current.parent in hand, no
            # extra query.
            ancestor_parent_user_id = _parent_user_id_of(current)
            ancestor_data = {
                "id": current.id,
                "username": current.user.username if current.user else "Unknown",
                "llm_model": current.llm_model,
                **_llm_label_fields(current),
                **by_loore_fields(current),
                "content": ancestor_content,
                **interrupted_fields(
                    current, current_user.id, ancestor_content),
                "preview": make_preview(said_only(
                    current, ancestor_content, current_user.id)),
                "node_type": current.node_type,
                "child_count": child_count,
                "created_at": iso_utc(current.created_at),
                "user_id": current.user_id,
                "parent_user_id": ancestor_parent_user_id,
                # Needed by the frontend auto-generate guard, which
                # checks ai_usage across [node, ...ancestors] before
                # firing an LLM reply. Without it ancestors look like
                # ai_usage=undefined and the guard silently fails.
                **_ai_usage_fields(current),
                # Same undefined trap for Edit-from-ancestor: NodeForm
                # would fall back to the user's default privacy AND
                # persist it on save.
                "privacy_level": current.privacy_level,
            }
            ancestor_data.update(
                _system_prompt_fields(current, current_user.id))
            ancestors.insert(0, ancestor_data)
        elif status.get("deleted"):
            from backend.utils.privacy import shown_ai_usage_to
            ancestor_data = {
                **status,
                "child_count": child_count,
                "ai_usage": shown_ai_usage_to(current),
                "privacy_level": current.privacy_level,
            }
            ancestor_data.update(
                _system_prompt_fields(current, current_user.id))
            ancestors.insert(0, ancestor_data)
        # else: status.get('inaccessible') — skip entirely (no leak of
        # structural fact "something is here" to a viewer who never had
        # access).

    # Filter children by privacy. Tombstones the viewer had pre-deletion
    # access to are included; serialize_node_recursive renders them with
    # the deletion shape and recurses into their (possibly alive) children.
    def _child_visible(child):
        if can_user_access_node(child, current_user.id):
            return True
        if child.deleted_at is None and not owner_hidden(child):
            return False
        s = serialize_node_status(child, current_user.id)
        return s is not None and not s.get("inaccessible")

    visible_children = [c for c in _children_shown(node, current_user.id)
                        if _child_visible(c)]

    # Compute the focal node's effective owner so first-level children
    # carry the right parent_user_id without an N+1.
    focal_as_parent_user_id = _as_parent_user_id(node)

    # Serialize children first (pruned tombstones drop out) so child_count
    # reflects what the viewer actually sees.
    serialized_children = [
        serialized for serialized in (
            serialize_node_recursive(
                child, current_user.id,
                parent_user_id=focal_as_parent_user_id,
            )
            for child in visible_children
        ) if serialized is not None
    ]
    _order_and_count_children(serialized_children)
    focal = _focal_own_fields(node, current_user.id)
    in_read_thread = bool(
        read_prompt_above
        or focal.get("read_reply")
        or node.get_prompt_key() in READ_PROMPT_KEYS
        or CA_TWEETS_PATTERN.search(focal.get("content") or ""))
    # Has this thread produced picks yet? Before the first read reply the
    # thread page's read action is "Read" (and the generic LLM Response
    # is not offered: a reply there would be that read); after it, "Read
    # further". Two queries over the chain (ca_feed.read_reply_ids), only
    # in a read thread.
    read_reply_above = False
    chain_reads = frozenset()
    if in_read_thread:
        from backend.utils.ca_feed import read_reply_ids
        alive = [n for n in ancestor_nodes if n.deleted_at is None] + [node]
        chain_reads = read_reply_ids(alive)
        read_reply_above = bool(chain_reads)
    # What a new reply under this node starts with (#362): the reply form
    # pre-selects it. The node's own ai_usage, except in the owner's read
    # thread, where the walk looks through the read (reply_ai_usage; only
    # there, so other threads pay no chain queries).
    from backend.utils.privacy import INPUT_MARKS, shown_ai_usage_to
    reply_usage = shown_ai_usage_to(node) or current_user.default_ai_usage
    # An AI reply written from posts fetched from X (#689), from another
    # person's writing in a shared thread, or from an errand's pages, is
    # Chat by construction: the walk looks through it too.
    x_capped_reply = (node.node_type == "llm"
                      and node.unlicensed_input in INPUT_MARKS)
    if ((in_read_thread or x_capped_reply)
            and (node.human_owner_id or node.user_id) == current_user.id):
        from backend.utils.llm_nodes import reply_ai_usage
        reply_usage = reply_ai_usage(
            node, current_user, parent_content=focal.get("content"))
    # A thread started from the Glean card (#435): its root carries the
    # stamp, and every turn offers the Glean button. The chain is in hand.
    from backend.utils.glean import is_glean_root
    # How long the next AI reply under this node would be (#648): null,
    # "notice" from 90 % of the limit (the reply form says the thread is
    # getting long), or "limit" (no AI reply here; the form offers a new
    # thread), with ``thread_length_message`` at the limit (the text for
    # why: the thread's length, or an entry or what it quotes). Only for
    # the node's owner, the one who asks for replies under it. No content
    # read, no provider called (utils/thread_size).
    length_fields = {"thread_length": None}
    if is_node_owner(node, current_user.id):
        from backend.utils.thread_size import PathChain, thread_length_fields
        length_fields = thread_length_fields(
            node, current_user.id,
            chain=PathChain([node] + ancestor_nodes, chain_reads),
            user=current_user)
    node_data = {
        **focal,
        "child_count": len(serialized_children),
        "ancestors": ancestors,
        "children": serialized_children,
        "in_read_thread": in_read_thread,
        "read_reply_above": read_reply_above,
        "reply_ai_usage": reply_usage,
        "glean_thread": is_glean_root(
            ancestor_nodes[-1] if ancestor_nodes else node),
        **length_fields,
    }
    # Write tool calls of the viewer's replies in this thread that wait
    # for their approval (utils/tool_approvals, Peter 2026-11-12): one
    # indexed query over the nodes already in hand.
    from backend.utils.tool_approvals import pending_for_user
    pending = pending_for_user(current_user.id, [n.id for n in render_set])
    if pending:
        node_data["pending_approvals"] = pending
    # A long entry is saved as a chain of parts, and its reply goes under
    # the last one: on an earlier part, the owner's page looks there for
    # a reply. The subtree is prefetched above, so this costs no query.
    from backend.utils.node_split import split_chain_tip
    tip = split_chain_tip(node)
    if tip is not node and is_node_owner(node, current_user.id):
        node_data["split_tip_id"] = tip.id
    # The owner opened a finished Read reply (FeedRender.opened_at, once).
    # Last, because it commits: the payload above is built.
    if focal.get("read_reply"):
        from backend.utils.ca_feed import mark_read_reply_opened
        mark_read_reply_opened(node, current_user.id)
    return jsonify(node_data), 200

# Resolve {quote:ID} placeholders in a node's content for frontend rendering.
@nodes_bp.route("/<int:node_id>/resolve-quotes", methods=["GET"])
@login_required
def resolve_node_quotes(node_id):
    """
    Return quote metadata for frontend rendering of {quote:ID} placeholders.

    Returns:
        {
            "quotes": {
                "123": { "id": 123, "content": "...", "username": "...", ... },
                "456": null  // if not accessible
            },
            "has_quotes": true
        }
    """
    # A node the user cannot see gets the same 404 as a missing one.
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    content = node.get_content()
    # Node quotes + external-reference quotes ({quote_ext:ID}) in one pass
    quote_ids = find_quote_ids(content)
    ext_quote_ids = find_ext_quote_ids(content)

    if not quote_ids and not ext_quote_ids:
        return jsonify({
            "quotes": {},
            "external_quotes": {},
            "has_quotes": False
        }), 200

    quote_data = get_quote_data(quote_ids, current_user.id) \
        if quote_ids else {}
    # External references resolve against the node's human owner (whoever
    # imported them): quoting one into a node publishes it to anyone who
    # can see the node itself, which the check above already gates.
    ext_owner_id = node.human_owner_id or node.user_id
    ext_quote_data = get_ext_quote_data(ext_quote_ids, ext_owner_id) \
        if ext_quote_ids else {}
    if ext_quote_ids and ext_owner_id != current_user.id:
        # The quoted text is published with the node; the owner's read
        # mark and verdict on each reference are not. Another viewer gets
        # the quotes without them (the bubbles show them to the owner
        # only anyway). An introduction somebody thinks about in the entry
        # names another person: it opens for the owner alone, whoever may
        # read the entry later.
        from backend.models import SOURCE_INTRODUCTION
        for item_id, quote in ext_quote_data.items():
            if quote is not None and quote["source"] == SOURCE_INTRODUCTION:
                ext_quote_data[item_id] = None
            elif quote is not None:
                quote.pop("read_at", None)
                quote.pop("feedback", None)
    elif ext_quote_ids:
        # The owner's controls show the verdict that counts for the
        # recommendation this reply made (#352), where it has one.
        from backend.models import FeedPick
        from backend.utils.reference_log import outcomes
        recs = FeedPick.query.filter(
            FeedPick.node_id == node.id,
            FeedPick.external_item_id.in_(ext_quote_ids)).all()
        counted = outcomes(recs)
        for rec in recs:
            data = ext_quote_data.get(rec.external_item_id)
            if data is not None:
                data.update(_recommendation_fields(rec, rec.item, counted))

    return jsonify({
        "quotes": quote_data,
        "external_quotes": ext_quote_data,
        "has_quotes": True
    }), 200


# Titles for in-text links to other nodes (`https://loore.org/node/123`).
# MarkdownBody swaps a bare node URL for the target's title; this is the
# batch lookup behind it. One request per rendered body, ids deduplicated
# and capped, DEKs unwrapped in one concurrent batch like the Log page.
NODE_TITLES_MAX_IDS = 50


def node_link_title(node, viewer_id=None):
    """The text a link to *node* should show *viewer_id*: the name they
    gave the thread for their Log, when the node is its root and theirs;
    else the first line of its content stripped of markdown markers (the
    same rule the Log card and the public article page use), as anybody
    else sees the thread; of an answer that was spoken over, only what was
    said."""
    from backend.utils.public_html import split_title
    thread = (getattr(node, "thread", None)
              if is_node_owner(node, viewer_id) else None)
    if thread is not None:
        name = (thread.get_name() or "").strip()
        if name:
            return name
    title, _ = split_title(said_only(node, node.get_content(), viewer_id))
    return title


@nodes_bp.route("/titles", methods=["GET"])
@login_required
def get_node_titles():
    """Resolve `?ids=1,2,3` to `{"titles": {"1": {"title": ...}, "2": null}}`.

    null means the viewer cannot see the node (missing, or private to
    someone else) — the client shows "[Node inaccessible]", so the
    response never reveals whether the id exists. A soft-deleted node the
    viewer could see before deletion comes back as `{"deleted": true}`,
    the same distinction the quote resolver draws."""
    from backend.utils.encryption import prefetch_deks
    raw = request.args.get("ids", "")
    ids = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit() and int(part) not in ids:
            ids.append(int(part))
    ids = ids[:NODE_TITLES_MAX_IDS]
    if not ids:
        return jsonify({"titles": {}}), 200

    nodes = {n.id: n for n in Node.query.filter(Node.id.in_(ids)).all()}
    visible = [
        nodes[i] for i in ids
        if i in nodes and can_user_access_node(nodes[i], current_user.id)
    ]
    # A node whose author deleted the account (#269) titles as deleted,
    # as it quotes and shows in threads.
    deleted = {
        i for i in ids
        if i in nodes
        and (nodes[i].deleted_at is not None or owner_hidden(nodes[i]))
        and can_user_view_tombstone(nodes[i], current_user.id)
    }
    threads = {
        t.root_node_id: t
        for t in Thread.query.filter(
            Thread.root_node_id.in_([
                n.id for n in visible if is_node_owner(n, current_user.id)])
        ).all()
    } if visible else {}
    prefetch_deks(
        [n.content for n in visible if n.id not in threads]
        + [t.name for t in threads.values()]
    )
    titles = {}
    for i in ids:
        node = nodes.get(i)
        if i in deleted:
            titles[str(i)] = {"id": i, "deleted": True, "title": None}
            continue
        if node is None or node not in visible:
            titles[str(i)] = None
            continue
        titles[str(i)] = {"id": i, "title": node_link_title(
            node, current_user.id)}
    return jsonify({"titles": titles}), 200


@nodes_bp.route("/models", methods=["GET"])
@login_required
def get_models():
    """The active (non-deprecated) models for the pickers, newest first
    within each provider. ``featured`` models make the short list;
    ``read`` models are the only ones the Read button offers (#355);
    ``chat`` models are the only ones every other picker offers (LLM
    Response, the Account default). A read-only model (read, not chat)
    stays in the list so the Read picker can offer it; a client that
    ignores ``chat`` still cannot chat with it (a reply that is not a
    read is refused with 400 ``code: model_read_only``).

    ``read`` is this user's: the models they may run a Glean on
    (glean.glean_choices; Peter, 2026-12-21): every read model for an
    admin, Luna and Haiku for everyone else, an account that keeps to one
    provider too. ``glean_name`` is the name the Glean picker shows
    for such a model: the display name for an admin, the name without its
    version for everyone else ("Luna", "Haiku"). The routes refuse any
    other model for a Glean (routes/read.py), so the list is for display
    only, and an older app that reads ``read`` alone already shows the
    person's own choices."""
    from backend.utils.glean import glean_choices, glean_labels
    supported = current_app.config["SUPPORTED_MODELS"]
    choices = glean_choices(current_user)
    labels = glean_labels(current_user, choices)
    models = []
    for model_id, cfg in supported.items():
        if "provider" not in cfg or cfg.get("deprecated"):
            continue
        entry = {"id": model_id, "name": cfg["display_name"],
                 "provider": cfg["provider"],
                 "featured": bool(cfg.get("featured")),
                 "read": model_id in labels,
                 "chat": bool(cfg.get("chat", True))}
        if model_id in labels:
            entry["glean_name"] = labels[model_id]
        models.append(entry)
    return jsonify({"models": models}), 200


def _model_purpose():
    """``?purpose=`` of the default-model endpoints: "chat" (a reply,
    the default) or "read" (the Read button); None when invalid."""
    purpose = request.args.get("purpose") or "chat"
    return purpose if purpose in ("chat", "read") else None


# Get the default model from server config
@nodes_bp.route("/default-model", methods=["GET"])
@login_required
def get_default_model():
    """Return the LLM model that would be used for a fresh thread:
    user.preferred_model → DEFAULT_LLM_MODEL, or READ_DEFAULT_MODEL for
    ``?purpose=read`` (see resolve_chat_model / resolve_read_model)."""
    purpose = _model_purpose()
    if purpose is None:
        return jsonify({"error": "purpose must be 'chat' or 'read'"}), 400
    if purpose == "read":
        model_id, source = _suggested_read_model(None)
    else:
        model_id, source = resolve_chat_model(None, current_user)
    return jsonify({"suggested_model": model_id, "source": source}), 200


def _suggested_read_model(anchor):
    """The Glean picker's default: the glean model set for the user's
    provider (#435; GPT-5.6 Luna for both during testing); (None,
    "unavailable") when that provider has no glean model."""
    from backend.utils.glean import GleanModelUnavailable
    try:
        return resolve_read_model(anchor, user=current_user)
    except GleanModelUnavailable:
        return None, "unavailable"


# Get the suggested model for a new LLM response based on the thread's context
@nodes_bp.route("/<int:node_id>/suggested-model", methods=["GET"])
@login_required
def get_suggested_model(node_id):
    """The model a new reply under *node_id* defaults to: the same walk
    the reply routes apply when no model is sent. ``?purpose=read`` asks
    for the Read button's default instead. ``source`` is "predecessor"
    when an earlier reply in the thread decided it."""
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()
    purpose = _model_purpose()
    if purpose is None:
        return jsonify({"error": "purpose must be 'chat' or 'read'"}), 400
    if purpose == "read":
        model_id, source = _suggested_read_model(node)
    else:
        model_id, source = resolve_chat_model(node, current_user)
    return jsonify({"suggested_model": model_id, "source": source}), 200

# Request an LLM response based on the thread (the ancestors' texts are joined as a prompt).
@nodes_bp.route("/<int:node_id>/llm", methods=["POST"])
@login_required
@require_spend_headroom
def request_llm_response(node_id):
    from backend.llm_providers import LLMProvider

    parent_node = Node.query.get_or_404(node_id)
    data = request.get_json(silent=True) or {}

    # Generation is allowed only on your OWN nodes (#228): on a public
    # thread you respond first (a public reply of yours), then generate on
    # your own branch — the completion is attributed and billed to you.
    # (Also closes a latent gap: this route never checked ownership.)
    # Circles follow the same rule (Peter, 2026-11-12: "public rule"):
    # a member of a shared thread, the author included, writes their own
    # reply there first and asks under it. The reply under their own
    # node is theirs, written by their own model, and a reply in the
    # thread (llm_nodes.create_llm_placeholder).
    from backend.utils import circles as cz
    owner_id = parent_node.human_owner_id or parent_node.user_id
    if owner_id != current_user.id:
        return jsonify({
            "error": "You can only request an AI response on your own "
                     "nodes. Reply first, then generate on your reply.",
        }), 403
    in_thread = (
        cz.circles_enabled(current_user)
        and cz.reply_thread_entry(parent_node, current_user.id) is not None)

    # A long entry is saved as a chain of parts: asked on any part, the
    # reply goes under the last one, so it reads the whole entry. The
    # parts are the same author's (split_chain_tip), so the check above
    # holds for the tip.
    from backend.utils.node_split import split_chain_tip
    parent_node = split_chain_tip(parent_node)

    # Get and validate the model from request body
    model_id = data.get("model")
    source_mode = data.get("source_mode")
    # Circles: the model is the requester's own. One they named in the
    # request, else the one resolved below, which never takes the model
    # of another member's reply (llm_nodes.resolve_chat_model).

    # The clients' automatic request (auto-generate after an entry) says
    # so: none under a node other people can read (Peter, 2026-11-12).
    # LLM Response, the user's own request, is not automatic.
    if data.get("auto_generate") is True:
        refused = auto_generate_refusal(parent_node)
        if refused is not None:
            return auto_generate_off_response(refused)

    if source_mode is not None and source_mode not in ("voice", "textmode"):
        return jsonify({"error": f"Invalid source_mode: {source_mode}"}), 400
    # A Voice reply asked for here (no client does today) waits like any
    # Voice turn while a change the AI proposed in the thread waits for the
    # user's approval (Peter, 2026-11-12). LLM Response itself does not.
    if source_mode == "voice":
        from backend.utils.tool_approvals import (
            approval_pending_response, waiting_in_thread,
        )
        waiting = waiting_in_thread(current_user.id, parent_node)
        if waiting:
            return approval_pending_response(waiting)

    if not model_id:
        # Walks ancestry from parent_node → user.preferred_model → DEFAULT.
        model_id = pick_model_for_generation(parent_node, current_user)

    # Validate model is supported
    if model_id not in current_app.config["SUPPORTED_MODELS"]:
        return jsonify({
            "error": f"Unsupported model: {model_id}",
            "supported_models": list(current_app.config["SUPPORTED_MODELS"].keys())
        }), 400

    # Create placeholder LLM node and enqueue task. The reply takes the
    # parent's AI usage; it is private whatever the parent's privacy
    # (create_llm_placeholder, Peter 2026-11-12).
    from backend.utils.node_deletion import ParentDeletedError
    try:
        # The reply is private whatever is asked for (Peter, 2026-11-12):
        # in a shared thread too, only its requester reads it until they
        # share it with the thread through Edit. A prompt someone else
        # wrote in the thread that fills the requester's own data or
        # turns tools on acts only for exactly what the requester saw
        # named in the dialog: the request carries that key, and it is
        # checked again here and when the task runs (a prompt can be
        # edited in between).
        reads_meta = None
        if in_thread:
            reads_info = cz.ai_reply_reads_info(
                parent_node, current_user.id)
            reads_key = reads_info["ai_reads_key"]
            if reads_key:
                # The dialog sends "private:<key>". The bare key, sent
                # by clients from before every AI reply was private
                # (agreed to in a dialog that named the readers), says
                # at least as much and is accepted too.
                ack = data.get("ai_reads_ack")
                agreed = ack in (reads_key, f"private:{reads_key}")
                if not agreed:
                    return jsonify({
                        "error": cz.AI_READS_CHANGED,
                        "code": cz.AI_READS_CHANGED_CODE,
                        **reads_info,
                    }), 409
                reads_meta = [{"name": cz.AI_READS_MARKER,
                               "key": reads_key}]
        llm_node, task_id = create_llm_placeholder(
            parent_node.id, model_id, current_user.id,
            ai_usage=parent_node.ai_usage,
            source_mode=source_mode,
            meta=reads_meta,
        )
    except ParentDeletedError as e:
        # Race A: parent was soft-deleted between the route's auth check
        # and the locking re-fetch inside create_llm_placeholder. Surface
        # 410 so the frontend can show "this node was deleted" UX.
        return jsonify({"error": str(e)}), 410
    except UserExportValidationError as e:
        # Misconfigured {user_export} placeholder — abort BEFORE creating
        # any LLM node so the user's Log isn't polluted with a stub
        # failed response. Frontend surfaces this message as a toast.
        return jsonify({"error": str(e)}), 400
    except AIUsageRefused as e:
        # The node, a node above it, or the reply's own setting keeps the
        # thread away from AI: no reply, nothing created.
        return ai_usage_refused_response(e)
    except ReadOnlyModelRefused as e:
        # A chat reply asked for on a read-only model: refused, never
        # moved to another model. Nothing created.
        return read_only_model_response(e)
    except ThreadTooLong as e:
        # The thread's next prompt would be over the limit (#648): no
        # reply, nothing created. The form then shows the limit's message.
        db.session.rollback()
        return thread_too_long_response(e)

    current_app.logger.info(f"Enqueued LLM completion task {task_id} for parent node {parent_node.id}, new node {llm_node.id}")

    return jsonify({
        "message": "LLM response generation started",
        "task_id": task_id,
        "status": "pending",
        "node_id": llm_node.id
    }), 202


# Create a linked node – allowing the user to reference another node either as a link alone or with additional text.
@nodes_bp.route("/<int:node_id>/link", methods=["POST"])
@login_required
def add_linked_node(node_id):
    data = request.get_json()
    linked_node_id = data.get("linked_node_id")
    additional_text = data.get("content", "")  # Optional extra text.
    if not linked_node_id:
        return jsonify({"error": "linked_node_id is required"}), 400
    # Validate that the node to be linked exists, is visible to the user
    # and is alive. A node the user cannot see gets the same 404 as one
    # that does not exist; a deleted one the user could see gets a 410.
    linked_node = Node.query.get(linked_node_id)
    if linked_node is None or not can_user_see_node_or_tombstone(
            linked_node, current_user.id):
        return jsonify({"error": "Linked node not found"}), 404
    if linked_node.deleted_at is not None:
        return jsonify({"error": "Linked node has been deleted"}), 410
    # Race A guard: lock parent and reject if soft-deleted or not visible.
    from backend.utils.node_deletion import assert_parent_alive
    err = assert_parent_alive(node_id)
    if err is not None:
        return err
    parent_node = Node.query.get_or_404(node_id)
    from backend.utils.tokens import approximate_token_count as _atc5
    new_node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=parent_node.id,
        node_type="link",
        linked_node_id=linked_node_id,
        token_count=_atc5(additional_text),
    )
    new_node.set_content(additional_text)
    db.session.add(new_node)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": "DB error adding linked node"}), 500
    return jsonify({
        "message": "Linked node added",
        "node": {
            "id": new_node.id,
            "content": new_node.get_content(),
            "node_type": new_node.node_type,
            "linked_node_id": new_node.linked_node_id,
            "created_at": iso_utc(new_node.created_at),
            "username": current_user.username
        }
    }), 201

# ---------------------------------------------------------------------------
# Voice‑Mode endpoints
# ---------------------------------------------------------------------------


@nodes_bp.route("/<int:node_id>/audio", methods=["GET"])
@login_required
def get_audio_urls(node_id):
    """Return JSON with URLs for original or TTS audio associated with a node.

    Response: 200 OK – `{ original_url: str|null, tts_url: str|null }`
              202 Accepted – when TTS generation is in progress
              404     – when neither audio exists and no generation in progress,
                        or the node is not visible to the user.
    """
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    # Public nodes: any authenticated user can listen.
    # Non-public nodes: require voice-mode (admin or paid plan), except
    # the owner's own recording while payments are on (#438).
    own_only = False
    if node.privacy_level != "public":
        if not current_user.has_voice_mode:
            if not _own_recording(node):
                return jsonify({"error": "Voice mode not enabled for this account"}), 403
            own_only = True

    def _media_file_exists(url):
        """Check if the file (or its .enc version) exists on disk."""
        if not url:
            return False
        # Strip any cache-busting query string (e.g. tts.mp3?v=123, #66)
        # before resolving the on-disk path.
        rel_path = url.replace("/media/", "", 1).split("?", 1)[0]
        file_path = AUDIO_STORAGE_ROOT / rel_path
        enc_path = AUDIO_STORAGE_ROOT / (rel_path + '.enc')
        return file_path.is_file() or enc_path.is_file()

    # Only return URLs for files that actually exist on disk
    original_url = node.audio_original_url if _media_file_exists(node.audio_original_url) else None
    tts_url = node.audio_tts_url if _media_file_exists(node.audio_tts_url) else None
    if tts_url is None and _is_signup_question(node):
        # The question an uninvited person's answer thread opens with:
        # its speech is the one file made for everyone, when it is there.
        from backend.utils.signup_reflection import question_audio_url
        tts_url = question_audio_url()
    if own_only:
        # The recording only: no speech for an account without Voice mode.
        tts_url = None

    # Check if audio chunks exist (streaming transcription nodes)
    has_audio_chunks = False
    if node.streaming_transcription:
        chunk_dir = AUDIO_STORAGE_ROOT / f"nodes/{node.user_id}/{node_id}"
        has_audio_chunks = bool(list_streaming_audio_files(chunk_dir))

    if original_url or tts_url or has_audio_chunks:
        return jsonify({
            "original_url": original_url,
            "tts_url": tts_url,
            "has_audio_chunks": has_audio_chunks,
        }), 200

    # Check if TTS generation is in progress
    if not own_only and node.tts_task_status in ['pending', 'processing']:
        return jsonify({
            "status": "generating",
            "message": "TTS generation in progress",
            "progress": node.tts_task_progress or 0,
            "task_id": node.tts_task_id
        }), 202  # 202 Accepted - request accepted but not yet completed

    # No audio and no generation in progress
    return jsonify({"error": "No audio available for this node"}), 404


@nodes_bp.route("/<int:node_id>/audio-chunks", methods=["GET"])
@login_required
def get_audio_chunks(node_id):
    """Return list of audio chunk URLs for streaming transcription nodes.

    For nodes recorded with streaming transcription, the audio is stored as
    multiple chunk files (chunk_0000.webm, chunk_0001.webm, etc.).

    Response: 200 OK – `{ chunks: [{url: "...", duration: 300.0}, ...] }`
              404     – when no chunks exist

    Note: Duration is obtained via ffprobe which correctly reads EBML metadata.
    Browsers incorrectly calculate duration from timestamps for WebM files
    with non-zero start times (common with MediaRecorder timeslice recordings).
    """
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    # Public nodes: any authenticated user can listen.
    # Non-public nodes: require voice-mode (admin or paid plan), except
    # the owner's own recording while payments are on (#438).
    if node.privacy_level != "public":
        if not current_user.has_voice_mode and not _own_recording(node):
            return jsonify({"error": "Voice mode not enabled for this account"}), 403

    # Check if this is a streaming transcription node with chunks
    if not node.streaming_transcription:
        return jsonify({"error": "Not a streaming transcription node"}), 404

    # Find chunk files on disk. Helper handles both .webm and .mp4
    # recordings, chunk-vs-batch fallback, and plain-vs-encrypted preference.
    chunk_dir = AUDIO_STORAGE_ROOT / f"nodes/{node.user_id}/{node_id}"
    chunk_files = list_streaming_audio_files(chunk_dir)
    if not chunk_files:
        return jsonify({"error": "No audio chunks found"}), 404

    # Build chunk info with URLs and durations
    # Duration from ffprobe is accurate; browser's audio.duration is not
    # for WebM files with continuous timestamps across chunks
    chunks = []
    for f, duration in zip(chunk_files, _recorded_files_seconds(chunk_files)):
        # Strip .enc from filename for URL (media route handles .enc fallback)
        fname = f.name
        if fname.endswith('.enc'):
            fname = fname[:-4]
        url = f"/media/nodes/{node.user_id}/{node_id}/{fname}"
        if duration is None:
            duration = 300.0
        chunks.append({"url": url, "duration": duration})

    return jsonify({"chunks": chunks}), 200


# Heuristic: how long a recorded file's length, measured for
# /audio-chunks, is kept in Redis. The key holds the file's path, size and
# modification time, so a file that changes is measured again; a
# recording's files do not change once written. 30 days bounds the keys a
# recording leaves; a key that expires or is lost costs one more
# measurement of that file.
AUDIO_SECONDS_KEPT_FOR = 30 * 24 * 60 * 60
# Heuristic: how long a measurement that gave no length (ffprobe timed out
# or stated none) is kept: a few minutes, so a busy moment does not fix a
# file at the fallback length, while requests in between do not decrypt
# and probe it again.
AUDIO_SECONDS_UNKNOWN_KEPT_FOR = 5 * 60


def _audio_seconds_key(f):
    try:
        st = f.stat()
    except OSError:
        return None
    rel = f.relative_to(AUDIO_STORAGE_ROOT).as_posix()
    return f"loore:audio_seconds:{rel}:{st.st_size}:{st.st_mtime_ns}"


def _measure_recorded_file(f):
    """The length ffprobe states for the recorded file *f* (decrypted to a
    temporary file first when encrypted), or None. Raises when it cannot
    be decrypted."""
    if not f.name.endswith('.enc'):
        return get_webm_duration(str(f))
    temp_path = decrypt_file_to_temp(str(f))
    try:
        return get_webm_duration(temp_path)
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def _recorded_files_seconds(files):
    """The length of each recorded file in *files* for /audio-chunks, in
    order (None when it cannot be told). Each file is measured once
    (decrypted and probed) and its length kept in Redis for
    AUDIO_SECONDS_KEPT_FOR (utils/run_locks.keep_value), read back for
    all files at once. A measurement that gave no length is kept for
    AUDIO_SECONDS_UNKNOWN_KEPT_FOR only, and a file that could not be
    decrypted is not kept: both are measured again. Without Redis every
    file is measured, as before."""
    from backend.utils import run_locks
    keys = [_audio_seconds_key(f) for f in files]
    present = [key for key in keys if key is not None]
    kept = dict(zip(present, run_locks.kept_values(present)))
    keeping = True
    out = []
    for f, key in zip(files, keys):
        value = kept.get(key) if key is not None else None
        if value is not None:
            try:
                out.append(float(value) if value else None)
                continue
            except ValueError:
                pass
        try:
            seconds = _measure_recorded_file(f)
        except Exception as e:
            current_app.logger.warning(
                "Failed to get duration for encrypted chunk %s: %s",
                f.name, describe_exception(e))
            out.append(None)
            continue
        if keeping and key is not None:
            # Not tried again in this request once Redis is unreachable.
            keeping = run_locks.keep_value(
                key, "" if seconds is None else repr(seconds),
                AUDIO_SECONDS_UNKNOWN_KEPT_FOR if seconds is None
                else AUDIO_SECONDS_KEPT_FOR)
        out.append(seconds)
    return out


@nodes_bp.route("/<int:node_id>/audio-download", methods=["GET"])
@login_required
def download_audio(node_id):
    """Download all audio chunks merged into a single file.

    Query params:
        format: 'original' (default) returns the merged source container
                as-is — .webm for desktop recordings, .mp4 for iOS
                recordings. The Content-Disposition filename carries
                the real extension.
                'mp3' re-encodes the merged audio to MP3 for portability.
                'webm' is accepted as a deprecated alias for 'original'
                — it predates MP4 recording, when source was always WebM.

    One download is prepared at a time per account, and at most
    AUDIO_DOWNLOAD_SLOTS on the server; a request beyond those is
    answered 429 (``download_busy``).
    """
    import subprocess
    from backend.utils.file_responses import send_temporary_file
    from backend.utils.webm_utils import INPUT_FORMAT_ARGS, concat_audio_files

    fmt = request.args.get('format', 'original').lower()
    if fmt == 'webm':
        # Deprecated alias — the param's literal meaning got misleading
        # once iOS recordings could be MP4. Treat as passthrough.
        fmt = 'original'
    if fmt not in ('original', 'mp3'):
        return jsonify({"error": "Unsupported format, use 'original' or 'mp3'"}), 400

    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    if node.privacy_level != "public":
        if not current_user.has_voice_mode and not _own_recording(node):
            return jsonify({"error": "Voice mode not enabled"}), 403

    if not node.streaming_transcription:
        return jsonify({"error": "Not a streaming transcription node"}), 404

    chunk_dir = AUDIO_STORAGE_ROOT / f"nodes/{node.user_id}/{node_id}"
    chunk_files = list_streaming_audio_files(chunk_dir)
    if not chunk_files:
        return jsonify({"error": "No audio files found"}), 404

    holds = _take_audio_download_holds(current_user.id)
    if holds is None:
        return jsonify({"error": AUDIO_DOWNLOAD_BUSY_TEXT,
                        "code": "download_busy"}), 429

    # Decrypt encrypted files to temp paths
    temp_files = []
    handed_off = False
    try:
        decrypted_paths = []
        for f in chunk_files:
            if f.name.endswith('.enc'):
                tmp = decrypt_file_to_temp(str(f))
                temp_files.append(tmp)
                decrypted_paths.append(tmp)
            else:
                decrypted_paths.append(str(f))

        # Detect source container so we ask ffmpeg for a matching output and
        # report the right Content-Type to the browser. MP4 sources need
        # re-encode during concat — stream-copy preserves duration but
        # corrupts per-packet timestamps across fMP4 batch boundaries,
        # producing a mostly-silent output.
        first = chunk_files[0].name
        if first.endswith('.mp4') or first.endswith('.mp4.enc'):
            src_suffix, mimetype, ext = '.mp4', 'audio/mp4', 'mp4'
            concat_codec = 'aac'
        else:
            src_suffix, mimetype, ext = '.webm', 'audio/webm', 'webm'
            concat_codec = None

        merged_path = concat_audio_files(
            decrypted_paths,
            output_suffix=src_suffix,
            reencode_codec=concat_codec,
        )
        temp_files.append(merged_path)

        output_path = merged_path

        if fmt == 'mp3':
            import tempfile
            mp3_fd, mp3_path = tempfile.mkstemp(suffix='.mp3')
            os.close(mp3_fd)
            temp_files.append(mp3_path)
            result = subprocess.run(
                ['ffmpeg', '-y', *INPUT_FORMAT_ARGS, '-i', merged_path,
                 '-c:a', 'libmp3lame', '-q:a', '2', mp3_path],
                capture_output=True, text=True, timeout=120,
            )
            if result.returncode != 0:
                current_app.logger.error(f"ffmpeg mp3 conversion failed: {result.stderr}")
                return jsonify({"error": "Failed to convert to MP3"}), 500
            output_path = mp3_path
            mimetype = 'audio/mpeg'
            ext = 'mp3'

        # The decrypted copies and the intermediate merge go now; the
        # output's name goes as soon as it is open (send_temporary_file),
        # and the holds end when the response does.
        temp_files.remove(output_path)
        _end_audio_download(temp_files, [])
        temp_files = [output_path]
        resp = send_temporary_file(
            output_path, on_close=lambda: _end_audio_download([], holds),
            mimetype=mimetype, as_attachment=True,
            download_name=f'node-{node_id}-recording.{ext}',
        )
        handed_off = True
        return resp

    finally:
        # Every other way out (an error, a failed conversion).
        if not handed_off:
            _end_audio_download(temp_files, holds)


# Heuristics: how many merged recording downloads (audio-download) are
# prepared at once. Each decrypts the whole recording and runs ffmpeg over
# all of it; a four-hour iPhone recording passes through about 1.4 GB of
# WAV on disk. One per account: a person downloads or listens to one
# recording at a time, and the apps fetch it once per listen. Two on the
# server: downloads of recordings are rare and most take seconds.
AUDIO_DOWNLOAD_SLOTS = 2
# How long a download's holds last when the request that took them never
# ends them (its worker was killed): longer than one merge's ffmpeg time
# limits together (600 s to decode, 600 s to encode, 120 s to MP3).
AUDIO_DOWNLOAD_HOLD_SECONDS = 30 * 60
AUDIO_DOWNLOAD_BUSY_TEXT = ("Another download of a recording is being "
                            "prepared. Please try again in a few minutes.")


def _take_audio_download_holds(user_id):
    """The holds a merged download takes (utils/run_locks): its account's
    and one of AUDIO_DOWNLOAD_SLOTS. None when the account's is taken or
    every slot is (nothing is held then). Without Redis every hold is
    granted, unlocked, as for the run locks."""
    from uuid import uuid4
    from backend.utils.run_locks import RunLock
    token = uuid4().hex
    own = RunLock(f"loore:audio_download:user:{user_id}", token,
                  AUDIO_DOWNLOAD_HOLD_SECONDS)
    if not own.acquire():
        return None
    for slot in range(AUDIO_DOWNLOAD_SLOTS):
        held = RunLock(f"loore:audio_download:slot:{slot}", token,
                       AUDIO_DOWNLOAD_HOLD_SECONDS)
        if held.acquire():
            return [own, held]
    own.release()
    return None


def _end_audio_download(temp_files, holds):
    """A merged download is over: its temporary files go and its holds
    are released."""
    for tmp in temp_files:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    for held in holds:
        held.release()


@nodes_bp.route("/<int:node_id>/tts", methods=["POST"])
@login_required
@voice_mode_required
def generate_tts(node_id):
    """Trigger (mock) TTS generation for the node.

    In a production setup this would queue a background task.  For the purpose
    of unit tests and the MVP we generate a dummy file synchronously and return
    `202 Accepted` (if generation was triggered) or `200 OK` (if it already
    exists). The user must be able to see the node (404 otherwise); the
    speech is billed to them.

    Speech that exists, or is already being made, is answered whatever the
    account's spend cap: it costs nothing more (a first letters' first
    message made ahead plays at the press, utils/first_reflection). Only a
    new run is refused for a capped account (402).
    """
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    # If original recording exists we stream that – generating TTS is not
    # allowed.
    if node.audio_original_url:
        return jsonify({"error": "Original audio exists – TTS not required"}), 409

    # Already generated?
    if node.audio_tts_url:
        return jsonify({"message": "TTS already available", "tts_url": node.audio_tts_url}), 200

    # The question an uninvited person's answer thread opens with: its
    # speech is one file made once for everyone, never a speech request.
    if _is_signup_question(node):
        from backend.utils.signup_reflection import question_audio_url
        url = question_audio_url()
        if url:
            return jsonify({"message": "TTS already available",
                            "tts_url": url}), 200
        return jsonify({"error": QUESTION_NO_AUDIO,
                        "code": "question_audio_missing"}), 409

    # Already in progress (e.g. triggered by server-side LLM chain)?
    if node.tts_task_status in ('pending', 'processing'):
        current_app.logger.info(
            f"TTS already {node.tts_task_status} for node {node.id}, "
            f"task={node.tts_task_id} — skipping duplicate enqueue"
        )
        return jsonify({
            "message": "TTS generation already in progress",
            "task_id": node.tts_task_id,
            "status": node.tts_task_status,
            "node_id": node.id
        }), 202

    # A new run is spent on the account: not past its cap.
    from backend.utils.spend import spend_cap_response, user_is_capped
    if user_is_capped(current_user):
        return spend_cap_response(current_user)

    # New speech sends the text to a model: not for a node whose
    # ai_usage is 'none', a model's reply included, nor where the owner's
    # or the asking account's Default AI usage is None (Peter,
    # 2026-12-14). Speech already made is answered above.
    if not speech_allowed(node, current_user):
        return jsonify({"error": speech_refused_message(
            node, current_user)}), 403

    # Check that the speech engine's API key is configured
    api_key = get_speech_key(current_app.config)
    if not api_key:
        return jsonify({"error": "TTS not configured (missing API key)"}), 500

    # Enqueue async TTS generation task
    from backend.tasks.tts import generate_tts_audio

    # Set initial task status: a conditional UPDATE, so of requests at the
    # same moment one queues the task (the check above read the status
    # earlier in this request).
    from backend.utils.audio_storage import claim_tts_start
    if not claim_tts_start(Node, node.id):
        db.session.refresh(node)
        if node.audio_tts_url:
            return jsonify({"message": "TTS already available",
                            "tts_url": node.audio_tts_url}), 200
        return jsonify({
            "message": "TTS generation already in progress",
            "task_id": node.tts_task_id,
            "status": node.tts_task_status,
            "node_id": node.id
        }), 202

    # Enqueue task
    task = generate_tts_audio.delay(node.id, str(AUDIO_STORAGE_ROOT), requesting_user_id=current_user.id)

    # Store task ID
    node.tts_task_id = task.id
    db.session.commit()

    current_app.logger.info(f"Enqueued TTS generation task {task.id} for node {node.id}")

    return jsonify({
        "message": "TTS generation started",
        "task_id": task.id,
        "status": "pending",
        "node_id": node.id
    }), 202


# ---------------------------------------------------------------------------
# Async task status endpoints
# ---------------------------------------------------------------------------


@nodes_bp.route("/<int:node_id>/transcription-status", methods=["GET"])
@login_required
def get_transcription_status(node_id):
    """Get the current transcription status for a node."""
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    # Get task status from Celery if still processing
    task_info = None
    if node.transcription_task_id and node.transcription_status == 'processing':
        try:
            from backend.celery_app import celery
            task = celery.AsyncResult(node.transcription_task_id)

            if task.state == 'PROGRESS':
                task_info = task.info  # Contains progress and status message
            elif task.state == 'SUCCESS':
                # Task completed but DB not updated yet
                node.transcription_status = 'completed'
                db.session.commit()
        except Exception as e:
            # If Celery check fails, log and continue with DB status
            current_app.logger.warning(
                "Failed to check Celery task status: %s", describe_exception(e))
            # Don't fail the request - just return DB status without real-time info

    # The error text goes to the recording's author only, as the
    # warnings below and the transcription stream do.
    payload = {
        "node_id": node.id,
        "status": node.transcription_status,
        "progress": node.transcription_progress or 0,
        "error": (node.transcription_error
                  if node.user_id == current_user.id else None),
        "started_at": iso_utc(node.transcription_started_at),
        "completed_at": iso_utc(node.transcription_completed_at),
        "content": node.get_content() if node.transcription_status == 'completed' else None,
        "task_info": task_info  # Real-time progress from Celery
    }
    if (node.transcription_status == 'completed'
            and node.user_id == current_user.id):
        # A Text-mode upload's reply (#342) and why one was skipped, so
        # the form can land on the entry with ?awaitLlm or say why not.
        # Owner only: a warning can say the owner hit the spend cap.
        # A long transcript is split into a chain; tip_id is its last
        # part, as POST /nodes/ returns it: the node to open and to ask
        # a reply under.
        from backend.utils.node_split import split_chain_tip
        from backend.utils.task_warnings import load_task_warnings
        tip = split_chain_tip(node)
        payload["tip_id"] = tip.id
        reply = next((c for c in tip.children
                      if c.node_type == "llm" and c.deleted_at is None),
                     None)
        if reply is not None:
            payload["llm_node_id"] = reply.id
        warnings = load_task_warnings(node)
        if warnings:
            payload["warnings"] = warnings
    response = jsonify(payload)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


@nodes_bp.route("/<int:node_id>/llm-status", methods=["GET"])
@login_required
def get_llm_status(node_id):
    """Get the current LLM completion status for a node."""
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    # Get task status from Celery if still processing
    task_info = None
    created_node = None
    if node.llm_task_id:
        try:
            from backend.celery_app import celery
            task = celery.AsyncResult(node.llm_task_id)

            if task.state == 'PROGRESS':
                task_info = task.info
            elif task.state == 'SUCCESS' and node.llm_task_status not in (
                    'failed', 'cancelled'):
                # A task that returned after marking its node failed or
                # cancelled (spend cap, a withdrawn batch) keeps that.
                # Written on the owner's poll only; the task itself marks
                # the node completed too.
                if is_node_owner(node, current_user.id):
                    node.llm_task_status = 'completed'
                    db.session.commit()
                # Get the created node ID from task result. Its text goes
                # only to a user who may read that node itself: the final
                # node of a multi-step reply is private until shared.
                if task.result and 'llm_node_id' in task.result:
                    llm_node = Node.query.get(task.result['llm_node_id'])
                    if llm_node and can_user_access_node(
                            llm_node, current_user.id):
                        created_node = {
                            "id": llm_node.id,
                            "content": llm_node.get_content(),
                            "node_type": llm_node.node_type,
                            "llm_model": llm_node.llm_model,
                            "created_at": iso_utc(llm_node.created_at)
                        }
        except Exception as e:
            # If Celery check fails, log and continue with DB status
            current_app.logger.warning(
                "Failed to check Celery task status: %s", describe_exception(e))
            # Don't fail the request - just return DB status without real-time info

    # A failed reply's error text and the task's warnings go to the
    # reply's owner only; anyone else sees the status without them.
    owner = is_node_owner(node, current_user.id)
    response_data = {
        "node_id": node.id,
        "status": node.llm_task_status,
        "progress": node.llm_task_progress or 0,
        "error": node.llm_task_error if owner else None,
        "task_info": task_info,
        # Within-turn retrieval chaining (#158): non-null when this node was
        # finalized as an interim retrieval step and the answer lives on the
        # linked continuation node.
        "continuation_node_id": node.continuation_node_id,
        # #367: voice TTS that started before the reply finished (spoken
        # while written) — the browser attaches its TTS stream.
        "tts_task_status": node.tts_task_status,
        "tts_streaming": node.tts_task_id == "voice-stream",
    }
    # Why a refused reply failed, as a code the clients act on
    # ("thread_too_long", #648: the completion task measured the prompt
    # over the limit). Owner only, like the error text.
    if owner and node.llm_task_status == "failed":
        from backend.utils.thread_size import REFUSED_MARKER
        from backend.utils.tool_meta import get_tool_meta_entry
        refused = get_tool_meta_entry(node, REFUSED_MARKER)
        if refused and refused.get("code"):
            response_data["error_code"] = refused["code"]

    # Include content when completed (needed by VoicePage polling) and
    # when cancelled (a withdrawn read: the text says only that it was
    # cancelled; why is in "error", for the owner only).
    if node.llm_task_status in ('completed', 'cancelled'):
        response_data["content"] = node.get_content()
        response_data.update(interrupted_fields(node, current_user.id))
    # A finished reply: how long the thread is with it in it (#648), for
    # its owner, so the reply form and Voice show the notice or the limit
    # on this turn. Not on an interim step: its turn goes on.
    if (owner and node.llm_task_status == 'completed'
            and not node.continuation_node_id):
        from backend.utils.thread_size import thread_length_fields
        response_data.update(thread_length_fields(node, current_user.id))

    # Include tool call metadata if present: in full for the reply's
    # owner, each action's name and outcome for anyone else.
    if node.tool_calls_meta_stored:
        from backend.utils.tool_meta import tool_calls_meta_for
        visible = tool_calls_meta_for(node, current_user.id)
        if visible:
            response_data["tool_calls_meta"] = visible
            # The closing turn of a live conversation: its words are there,
            # and may be spoken, while its tools still run.
            from backend.utils.live_call_closing import (
                closing_fields, words_so_far)
            closing = closing_fields(node) if owner else {"closing": False}
            if closing["closing"]:
                response_data.update(closing)
                response_data.setdefault("content", words_so_far(node))
    # Batch stage ({ca_tweets}): the synchronous part is done and the
    # turn is queued at the provider. The thread page uses this to stop
    # the generate spinner and hand the wait to the pending node.
    batch = next((m for m in response_data.get("tool_calls_meta") or []
                  if isinstance(m, dict) and m.get("name") == "_batch"),
                 None)
    if batch and batch.get("status") in ("submitted", "cancelling") \
            and node.llm_task_status == "processing":
        response_data["stage"] = "batch"
        response_data["batch_submitted_at"] = batch.get("submitted_at")
    if batch and node.llm_task_status == "completed":
        from backend.models import FeedPick
        response_data["feed_picks_count"] = FeedPick.query.filter_by(
            node_id=node.id, kind="read").count()

    # Include user-facing task warnings (rendered as toasts by
    # frontend useLlmTaskWarnings hook). Always include the key so the
    # client can rely on its presence. Owner only: a warning can say the
    # owner hit the spend cap, or why their reply was not started.
    from backend.utils.task_warnings import load_task_warnings
    response_data["warnings"] = load_task_warnings(node) if owner else []

    if created_node:
        response_data["node"] = created_node

    # A finished Read reply returned to its owner's thread page counts as
    # opened (FeedRender.opened_at, once; a no-op for any other node) only
    # when the page says it is visible (?visible=1, sent by the web
    # client's poll while document.visibilityState is 'visible'). The page
    # keeps polling in a background tab, and a request without the flag (an
    # older client, the iPhone app today, a hidden tab) never counts. Last,
    # because it commits.
    if "content" in response_data and request.args.get("visible") == "1":
        from backend.utils.ca_feed import mark_read_reply_opened
        mark_read_reply_opened(node, current_user.id)

    response = jsonify(response_data)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


@nodes_bp.route("/<int:node_id>/tts-status", methods=["GET"])
@login_required
def get_tts_status(node_id):
    """Get the current TTS generation status for a node."""
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    # Get task status from Celery if still processing
    task_info = None
    if node.tts_task_id:
        try:
            from backend.celery_app import celery
            task = celery.AsyncResult(node.tts_task_id)

            if task.state == 'PROGRESS':
                task_info = task.info
            elif task.state == 'SUCCESS':
                node.tts_task_status = 'completed'
                db.session.commit()
            elif task.state == 'FAILURE':
                # The worker exception's type only: its text can quote
                # what the job was working on (Peter, 2026-10-20). The
                # failure reaches Sentry with its stack trace.
                task_info = {"error": type(task.info).__name__}
        except Exception as e:
            # If Celery check fails, log and continue with DB status
            current_app.logger.warning(
                "Failed to check Celery task status: %s", describe_exception(e))
            # Don't fail the request - just return DB status without real-time info

    response_data = {
        "node_id": node.id,
        "status": node.tts_task_status,
        "progress": node.tts_task_progress or 0,
        "task_info": task_info
    }

    # Include node data when completed
    if node.tts_task_status == 'completed':
        response_data["node"] = {
            "id": node.id,
            "audio_tts_url": node.audio_tts_url
        }

    response = jsonify(response_data)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


# ---------------------------------------------------------------------------
# Chunked upload endpoints
# ---------------------------------------------------------------------------

# The client names each chunked upload, and the name becomes a folder under
# chunks/<user id>/. The web app sends "<ms>-<base36>" and the iOS app
# "<ms>-<UUID prefix>"; only letters, digits, "-" and "_" are accepted.
_UPLOAD_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _upload_chunk_dir(upload_id):
    """The folder that stages the current user's upload *upload_id*, or
    None when *upload_id* is not a valid id or the folder, with symlinks
    resolved, would not sit directly in the user's own chunks folder.
    Every upload route builds the path here and nowhere else."""
    if not isinstance(upload_id, str) or not _UPLOAD_ID_RE.fullmatch(upload_id):
        return None
    user_chunks = (AUDIO_STORAGE_ROOT / "chunks" / str(current_user.id)).resolve()
    chunk_dir = (user_chunks / upload_id).resolve()
    if chunk_dir.parent != user_chunks:
        return None
    return chunk_dir


def _invalid_upload_id():
    return jsonify({"error": "Invalid upload_id"}), 400


def _upload_declaration_error(filesize, total_chunks):
    """The answer for an init whose file size or piece count no upload can
    have (utils/recording_limits), or None."""
    from backend.utils.recording_limits import (
        MAX_UPLOAD_CHUNK_BYTES, MAX_UPLOAD_CHUNKS, int_in_range,
    )
    if isinstance(filesize, bool) or not isinstance(filesize, int) \
            or filesize < 1:
        return jsonify({"error": "Invalid filesize",
                        "code": "invalid_upload_size"}), 400
    if filesize > MAX_AUDIO_BYTES:
        return jsonify({"error": "File too large",
                        "code": "file_too_large"}), 413
    fewest = -(-filesize // MAX_UPLOAD_CHUNK_BYTES)
    if int_in_range(total_chunks, fewest,
                    min(filesize, MAX_UPLOAD_CHUNKS)) is None:
        return jsonify({"error": "Invalid total_chunks",
                        "code": "invalid_upload_size"}), 400
    return None


def _fail_unfinished_upload(chunk_dir):
    """The app reports an upload failed (/upload/cleanup): its entry, still
    waiting for its file, ends ``failed``, so it no longer counts among the
    account's uploads in progress (utils/recording_limits)."""
    import json
    from backend.utils.recording_limits import UPLOAD_FAILED_TEXT
    try:
        with open(chunk_dir / "metadata.json") as f:
            node_id = json.load(f).get("node_id")
        node = db.session.get(Node, int(node_id))
    except (OSError, ValueError, TypeError):
        return
    if (node is None or node.user_id != current_user.id
            or node.transcription_status != "pending"
            or node.audio_original_url is not None):
        return
    node.transcription_status = "failed"
    node.transcription_error = UPLOAD_FAILED_TEXT
    db.session.commit()


def _hand_upload_to_transcription(node):
    """A finalized upload is handed to transcription: renewed, so it counts
    until its transcript is in (utils/recording_limits.UPLOAD_COUNTS_FOR).
    Its measured seconds were set with its file (pending_audio_seconds). An
    upload accepted at its start is transcribed, as a recording is
    (#341)."""
    node.upload_activity_at = datetime.utcnow()
    db.session.commit()


def _upload_chunk_too_large():
    return jsonify({"error": "This piece of the file is larger than Loore "
                             "accepts.",
                    "code": "chunk_too_large"}), 413


def _uploaded_bytes(chunk_dir, leave_out=None):
    """Bytes of the pieces an upload has stored (chunk_NNNN), without the
    piece *leave_out* (the copy a re-sent piece replaces)."""
    total = 0
    for path in chunk_dir.glob("chunk_*"):
        if path.name == leave_out:
            continue
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


# The entry's transcription error when its upload did not arrive as its
# init announced.
UPLOAD_SIZE_MISMATCH_TEXT = (
    "The file did not arrive complete. Please upload it again.")


def _upload_size_mismatch(chunk_dir, node, upload_id):
    """Refuse a finalize whose pieces do not add up to the announced file:
    the pieces and their folder go, and the entry's transcription ends
    failed with UPLOAD_SIZE_MISMATCH_TEXT."""
    import shutil
    current_app.logger.warning(
        "Upload %s refused at finalize: its pieces do not match the size "
        "its init announced", upload_id)
    shutil.rmtree(chunk_dir, ignore_errors=True)
    node.transcription_status = "failed"
    node.transcription_error = UPLOAD_SIZE_MISMATCH_TEXT
    db.session.commit()
    return jsonify({"error": UPLOAD_SIZE_MISMATCH_TEXT,
                    "code": "upload_size_mismatch"}), 400


@nodes_bp.route("/upload/init", methods=["POST"])
@login_required
@require_spend_headroom
def init_chunked_upload():
    """Initialize a chunked upload session.

    Creates a placeholder node and prepares for chunk reception. A capped
    user gets 402 before the node exists (#341); the chunks and finalize of
    an upload accepted here are not cap-checked.

    ``filesize`` must be a whole number of bytes up to MAX_AUDIO_BYTES (413
    ``file_too_large`` above it), and ``total_chunks`` a count its pieces
    can come in: at least the pieces of MAX_UPLOAD_CHUNK_BYTES the file
    needs, at most MAX_UPLOAD_CHUNKS and never more than the file has
    bytes (400 ``invalid_upload_size`` otherwise; utils/recording_limits).
    The chunks and finalize hold the upload to both.
    429 ``too_many_uploads`` while MAX_UPLOADS_IN_PROGRESS uploads of the
    account wait for their transcript.

    Request body:
    {
        "filename": "recording.m4a",
        "filesize": 190000000,
        "total_chunks": 38,
        "upload_id": "unique-id",
        "parent_id": 123,  // optional
        "node_type": "user"  // optional
    }

    Returns: { "node_id": 456, "upload_id": "unique-id" }
    """
    # Payments on (#438): no transcription without the paid set.
    from backend.utils.subscriptions import refuse_billed_call
    refused = refuse_billed_call(current_user, "transcribe")
    if refused is not None:
        return refused
    data = request.get_json() or {}

    filename = data.get("filename")
    filesize = data.get("filesize")
    total_chunks = data.get("total_chunks")
    upload_id = data.get("upload_id")
    parent_id = data.get("parent_id")
    # What a client creates is its own writing: "llm" and "link"
    # nodes are made by the server (create_llm_placeholder, the /link
    # route), whatever node_type a request names.
    node_type = "user"

    # Get privacy settings (with defaults)
    privacy_level = data.get("privacy_level", PrivacyLevel.PRIVATE)
    ai_usage = data.get("ai_usage", AIUsage.NONE)

    # Validate required fields
    if not all([filename, filesize, total_chunks, upload_id]):
        return jsonify({"error": "Missing required fields"}), 400
    chunk_dir = _upload_chunk_dir(upload_id)
    if chunk_dir is None:
        return _invalid_upload_id()

    # Validate file type
    if not _allowed_file(filename):
        return jsonify({"error": "Unsupported file type"}), 415

    # Validate file size and the pieces it is sent in
    err = _upload_declaration_error(filesize, total_chunks)
    if err is not None:
        return err
    # Other uploads of the account still wait for their transcript
    # (utils/recording_limits).
    from backend.utils.recording_limits import too_many_uploads_response
    too_many = too_many_uploads_response(current_user.id)
    if too_many is not None:
        return too_many

    # Validate privacy settings
    if not validate_privacy_level(privacy_level):
        return jsonify({"error": f"Invalid privacy_level: {privacy_level}"}), 400
    if not validate_ai_usage(ai_usage):
        return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400
    # No AI means no AI (#665): refused before the entry and the chunk
    # folder exist. Finalize asks again (the entry can be edited meanwhile).
    from backend.utils.recording_ai_usage import recording_refused_response
    refused = recording_refused_response(ai_usage, current_user)
    if refused is not None:
        return refused

    # Race A guard: lock parent and reject if soft-deleted.
    from backend.utils.node_deletion import assert_parent_alive
    err = assert_parent_alive(parent_id)
    if err is not None:
        return err
    # A day's public replies under other people's posts.
    from backend.utils.public_reply_limits import public_reply_refusal
    err = public_reply_refusal(current_user.id, parent_id, privacy_level)
    if err is not None:
        return err

    if parent_id:
        from backend.utils import circles as cz
        refused = cz.new_reply_refusal(Node.query.get(parent_id),
                                       privacy_level, current_user)
        if refused is not None:
            return refused

    agentic, auto_reply_model, err, auto_off = _upload_reply_options(
        data, parent_id, ai_usage, privacy_level)
    if err is not None:
        return err
    system_node = None
    if agentic:
        from backend.utils.session_helpers import create_agentic_root
        from backend.utils.glean import stamp_glean_entry
        system_node = create_agentic_root(
            current_user.id, "textmode", privacy_level, ai_usage)
        # Started from the Glean card (#435).
        stamp_glean_entry(system_node, current_user, data.get("entry"))

    # Create placeholder node
    placeholder_text = "[Voice note – upload in progress]"
    from backend.utils.recording_limits import upload_start_refusal
    from backend.utils.tokens import approximate_token_count as _atc3
    node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=system_node.id if system_node else parent_id,
        node_type=node_type,
        transcription_status='pending',
        upload_activity_at=datetime.utcnow(),
        privacy_level=privacy_level,
        ai_usage=ai_usage,
        token_count=_atc3(placeholder_text),
    )
    if parent_id and system_node is None:
        from backend.utils import circles as cz
        cz.join_reply(node, Node.query.get(parent_id), current_user.id)
    node.set_content(placeholder_text)
    # Counted again under the account's lock right before the insert.
    refused = upload_start_refusal(current_user.id)
    if refused is not None:
        return refused
    db.session.add(node)
    db.session.commit()

    # Create directory for chunk storage
    chunk_dir.mkdir(parents=True, exist_ok=True)

    # Store upload metadata
    metadata = {
        "node_id": node.id,
        "filename": filename,
        "filesize": filesize,
        "total_chunks": total_chunks,
        "uploaded_chunks": [],
        # Read back at finalize, which enqueues the transcription (#342).
        "auto_reply_model": auto_reply_model,
    }

    import json
    metadata_path = chunk_dir / "metadata.json"
    with open(metadata_path, "w") as f:
        json.dump(metadata, f)

    current_app.logger.info(
        f"Initialized chunked upload {upload_id} for node {node.id}: "
        f"{filename} ({filesize / (1024 * 1024):.1f} MB, {total_chunks} chunks)"
    )

    response = {
        "node_id": node.id,
        "upload_id": upload_id
    }
    if system_node is not None:
        response["conversation_id"] = system_node.id
    if auto_off is not None:
        response.update(llm_error=auto_off.message,
                        llm_error_code=auto_off.code)
    return jsonify(response), 201


@nodes_bp.route("/upload/chunk", methods=["POST"])
@body_limit(MAX_UPLOAD_CHUNK_BYTES + FORM_OVERHEAD_BYTES)
@login_required
def upload_chunk():
    """Receive and store a single chunk.

    Expects multipart/form-data with:
    - chunk: file blob
    - chunk_index: integer
    - upload_id: string
    - node_id: integer

    Held to what the init announced (utils/recording_limits): the index
    must be one of its pieces (400 ``chunk_index_out_of_range``) and the
    node its entry (400 ``upload_mismatch``); a piece over
    MAX_UPLOAD_CHUNK_BYTES (413 ``chunk_too_large``), or one that would take
    the pieces past the announced file size (413 ``upload_too_large``), is
    not stored. A re-sent piece replaces its earlier copy. An upload
    with no activity for UPLOAD_COUNTS_FOR takes no more pieces (410
    ``upload_expired``).
    """
    from backend.utils.recording_limits import (
        MAX_UPLOAD_CHUNK_BYTES, body_too_large,
    )
    # Larger than a piece can be: refused before the body is read.
    if body_too_large(MAX_UPLOAD_CHUNK_BYTES):
        return _upload_chunk_too_large()
    if "chunk" not in request.files:
        return jsonify({"error": "Missing chunk file"}), 400

    chunk_file = request.files["chunk"]
    chunk_index = request.form.get("chunk_index")
    upload_id = request.form.get("upload_id")
    node_id = request.form.get("node_id")

    if not all([chunk_index is not None, upload_id, node_id]):
        return jsonify({"error": "Missing required fields"}), 400
    chunk_dir = _upload_chunk_dir(upload_id)
    if chunk_dir is None:
        return _invalid_upload_id()

    try:
        chunk_index = int(chunk_index)
        node_id = int(node_id)
    except ValueError:
        return jsonify({"error": "Invalid chunk_index or node_id"}), 400

    # Verify node ownership
    node = Node.query.get_or_404(node_id)
    if node.user_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403

    # Save chunk
    if not chunk_dir.exists():
        return jsonify({"error": "Upload session not found"}), 404
    # An upload that no longer counts takes no more pieces
    # (utils/recording_limits.UPLOAD_COUNTS_FOR).
    from backend.utils.recording_limits import (
        UPLOAD_EXPIRED_TEXT, upload_expired,
    )
    if upload_expired(node):
        return jsonify({"error": UPLOAD_EXPIRED_TEXT,
                        "code": "upload_expired"}), 410

    import json
    metadata_path = chunk_dir / "metadata.json"
    with open(metadata_path, "r") as f:
        metadata = json.load(f)
    if metadata.get("node_id") != node_id:
        return jsonify({"error": "This piece belongs to another upload",
                        "code": "upload_mismatch"}), 400
    if not 0 <= chunk_index < metadata["total_chunks"]:
        return jsonify({"error": "This upload has no such piece",
                        "code": "chunk_index_out_of_range"}), 400

    # Stored under a name of its own, measured, then moved into place: a
    # piece too large never replaces a good copy, and a re-sent piece's
    # earlier copy is not counted twice.
    import uuid
    chunk_name = f"chunk_{chunk_index:04d}"
    staged = chunk_dir / f"upload-{uuid.uuid4().hex}"
    chunk_file.save(staged)
    size = staged.stat().st_size
    if size > MAX_UPLOAD_CHUNK_BYTES:
        staged.unlink(missing_ok=True)
        return _upload_chunk_too_large()
    if _uploaded_bytes(chunk_dir, leave_out=chunk_name) + size \
            > metadata["filesize"]:
        staged.unlink(missing_ok=True)
        return jsonify({
            "error": "The pieces are larger than the file announced",
            "code": "upload_too_large",
        }), 413
    os.replace(staged, chunk_dir / chunk_name)
    # A piece renews the upload (utils/recording_limits.touch_upload).
    from backend.utils.recording_limits import touch_upload
    touch_upload(node.id)
    db.session.commit()

    # Update metadata
    if chunk_index not in metadata["uploaded_chunks"]:
        metadata["uploaded_chunks"].append(chunk_index)
        metadata["uploaded_chunks"].sort()

    with open(metadata_path, "w") as f:
        json.dump(metadata, f)

    current_app.logger.debug(
        f"Received chunk {chunk_index} for upload {upload_id} "
        f"({len(metadata['uploaded_chunks'])}/{metadata['total_chunks']})"
    )

    return jsonify({
        "message": "Chunk received",
        "chunk_index": chunk_index,
        "uploaded_chunks": len(metadata["uploaded_chunks"]),
        "total_chunks": metadata["total_chunks"]
    }), 200


@nodes_bp.route("/upload/finalize", methods=["POST"])
@login_required
def finalize_chunked_upload():
    """Finalize a chunked upload by reassembling chunks into final file.

    Request body:
    {
        "upload_id": "unique-id",
        "node_id": 456
    }

    Returns: node info (same as create_node endpoint)

    An upload whose pieces do not add up to the size its init announced
    is refused (400 ``upload_size_mismatch``): its pieces and the
    assembled file are deleted, and its entry's transcription ends
    ``failed`` (UPLOAD_SIZE_MISMATCH_TEXT). 400 ``upload_mismatch`` for a
    node that is not the upload's entry.

    An upload accepted at its start (where the monthly usage limit is
    asked) is transcribed, as a recording is (#341); one with no activity
    for UPLOAD_COUNTS_FOR is not finalized (410 ``upload_expired``).
    """
    data = request.get_json() or {}
    upload_id = data.get("upload_id")
    node_id = data.get("node_id")

    if not all([upload_id, node_id]):
        return jsonify({"error": "Missing required fields"}), 400
    chunk_dir = _upload_chunk_dir(upload_id)
    if chunk_dir is None:
        return _invalid_upload_id()

    try:
        node_id = int(node_id)
    except ValueError:
        return jsonify({"error": "Invalid node_id"}), 400

    # Verify node ownership
    node = Node.query.get_or_404(node_id)
    if node.user_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403

    # Load metadata
    if not chunk_dir.exists():
        return jsonify({"error": "Upload session not found"}), 404

    import json
    metadata_path = chunk_dir / "metadata.json"
    with open(metadata_path, "r") as f:
        metadata = json.load(f)
    if metadata.get("node_id") != node_id:
        return jsonify({"error": "This entry belongs to another upload",
                        "code": "upload_mismatch"}), 400
    # An upload with no activity for a day is not finalized either
    # (utils/recording_limits.UPLOAD_COUNTS_FOR): its start was checked
    # against the usage limit a day ago.
    from backend.utils.recording_limits import (
        UPLOAD_EXPIRED_TEXT, upload_expired,
    )
    if upload_expired(node):
        return jsonify({"error": UPLOAD_EXPIRED_TEXT,
                        "code": "upload_expired"}), 410

    # Verify all chunks received
    expected_chunks = list(range(metadata["total_chunks"]))
    if metadata["uploaded_chunks"] != expected_chunks:
        missing = set(expected_chunks) - set(metadata["uploaded_chunks"])
        return jsonify({
            "error": "Incomplete upload",
            "missing_chunks": list(missing)
        }), 400
    # The pieces must hold the file the init announced, no more, no less;
    # checked before anything is assembled.
    if _uploaded_bytes(chunk_dir) != metadata["filesize"]:
        return _upload_size_mismatch(chunk_dir, node, upload_id)

    # One finalize of an upload goes on: the one that moves its pieces'
    # folder aside. Another one (sent twice at once, or again while the
    # first runs) finds no folder and gets the answer a finalize sent after
    # the upload finished gets.
    unclaimed = chunk_dir
    chunk_dir = unclaimed.with_name(unclaimed.name + ".finalizing")
    try:
        os.rename(unclaimed, chunk_dir)
    except OSError:
        return jsonify({"error": "Upload session not found"}), 404

    # Reassemble chunks
    filename = metadata["filename"]
    ext = filename.rsplit(".", 1)[-1] if "." in filename else "webm"

    target_dir = AUDIO_STORAGE_ROOT / f"user/{current_user.id}/node/{node.id}"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / f"original.{ext}"
    # Assembled and measured under a name of its own; it reaches
    # target_path once encrypted.
    import uuid
    staged = target_dir / f"original-upload-{uuid.uuid4().hex}.{ext}"

    current_app.logger.info(f"Reassembling {metadata['total_chunks']} chunks for upload {upload_id}")

    try:
        # Combine chunks into final file
        with open(staged, "wb") as outfile:
            for chunk_index in range(metadata["total_chunks"]):
                chunk_path = chunk_dir / f"chunk_{chunk_index:04d}"
                with open(chunk_path, "rb") as infile:
                    outfile.write(infile.read())

        # Verify file size
        final_size = staged.stat().st_size
        if final_size != metadata["filesize"]:
            staged.unlink(missing_ok=True)
            return _upload_size_mismatch(chunk_dir, node, upload_id)

        # Measured before it is encrypted: its seconds count toward the
        # account's usage at a start until its cost is recorded
        # (utils/recording_limits.pending_audio_seconds).
        # Written in this transaction (an UPDATE, so a re-read of the
        # entry keeps it) and committed below with the file's URL, before
        # the transcription is queued; `updated_at` stays (not an edit).
        from backend.utils.recording_limits import finalized_upload_seconds
        Node.query.filter(Node.id == node.id).update(
            {Node.audio_pending_seconds: finalized_upload_seconds(staged),
             Node.updated_at: Node.updated_at},
            synchronize_session=False)

        # Encrypt the assembled audio file at rest (URL stored without .enc)
        from backend.utils.encryption import encrypt_file_atomically
        encrypt_file_atomically(staged, target_path)

        # No AI means no AI (#665): init refused an entry set to None, but
        # the entry can be set to None while its chunks upload (read again
        # now, after the reassembly). The audio is kept and not
        # transcribed; the entry and its transcription status say why.
        db.session.refresh(node)
        from backend.utils.recording_ai_usage import (
            mark_not_transcribed, node_may_transcribe,
        )
        transcribe = node_may_transcribe(node)

        # Update node with audio info
        rel_path = target_path.relative_to(AUDIO_STORAGE_ROOT)
        node.audio_original_url = f"/media/{rel_path.as_posix()}"
        node.audio_mime_type = f"audio/{ext}"
        if transcribe:
            node.set_content("[Voice note – transcription pending]")
        else:
            mark_not_transcribed(node, metadata["filename"])
        db.session.commit()
    except BaseException:
        # Not finished: the pieces go back, so the upload can be finalized
        # again.
        staged.unlink(missing_ok=True)
        if chunk_dir.exists():
            try:
                os.rename(chunk_dir, unclaimed)
            except OSError:
                pass
        raise

    # Clean up chunks
    import shutil
    try:
        shutil.rmtree(chunk_dir)
        current_app.logger.info(f"Cleaned up chunks for upload {upload_id}")
    except Exception as e:
        current_app.logger.warning(
            "Failed to clean up chunks for upload %s: %s",
            upload_id, describe_exception(e))
    _hand_upload_to_transcription(node)

    # Enqueue transcription task
    api_key = get_openai_chat_key(current_app.config)
    if api_key and transcribe:
        from backend.tasks.transcription import transcribe_audio

        auto_reply_model = metadata.get("auto_reply_model")
        task = transcribe_audio.delay(
            node.id, str(target_path), metadata["filename"],
            **({"auto_reply_model": auto_reply_model}
               if auto_reply_model else {}))
        node.transcription_task_id = task.id
        db.session.commit()

        current_app.logger.info(f"Enqueued transcription task {task.id} for node {node.id}")

    return jsonify({
        "id": node.id,
        "audio_original_url": node.audio_original_url,
        "content": node.content,
        "node_type": node.node_type,
        "created_at": iso_utc(node.created_at),
        "transcription_status": node.transcription_status,
        "transcription_task_id": node.transcription_task_id
    }), 200


@nodes_bp.route("/upload/cleanup", methods=["POST"])
@login_required
def cleanup_chunked_upload():
    """Clean up a failed/cancelled chunked upload. Its entry, still waiting
    for its file, ends ``failed`` (UPLOAD_FAILED_TEXT), so it no longer
    counts among the account's uploads in progress
    (utils/recording_limits).

    Request body:
    {
        "upload_id": "unique-id"
    }
    """
    data = request.get_json() or {}
    upload_id = data.get("upload_id")

    if not upload_id:
        return jsonify({"error": "Missing upload_id"}), 400
    chunk_dir = _upload_chunk_dir(upload_id)
    if chunk_dir is None:
        return _invalid_upload_id()

    if chunk_dir.exists():
        import shutil
        _fail_unfinished_upload(chunk_dir)
        try:
            shutil.rmtree(chunk_dir)
            current_app.logger.info(f"Cleaned up failed upload {upload_id}")
            return jsonify({"message": "Cleanup successful"}), 200
        except Exception as e:
            current_app.logger.exception(
                "Cleanup failed for upload %s: %s", upload_id, describe_exception(e))
            return jsonify({"error": "Cleanup failed"}), 500

    return jsonify({"message": "Nothing to clean up"}), 200


# ---------------------------------------------------------------------------
# Streaming Transcription endpoints (real-time transcription during recording)
# ---------------------------------------------------------------------------


@nodes_bp.route("/streaming/init", methods=["POST"])
@login_required
@require_spend_headroom
def init_streaming_transcription():
    """Initialize a streaming transcription session.

    Creates a placeholder node ready to receive audio chunks that will be
    transcribed in real-time as they arrive.

    Request body:
    {
        "parent_id": 123,  // optional
        "node_type": "user",  // optional
        "privacy_level": "private",  // optional
        "ai_usage": "none",  // optional
        "chunk_interval_ms": 300000  // 5 minutes in milliseconds
    }

    Returns: { "node_id": 456, "session_id": "unique-session-id" }
    """
    # Payments on (#438): no transcription without the paid set.
    from backend.utils.subscriptions import refuse_billed_call
    refused = refuse_billed_call(current_user, "transcribe")
    if refused is not None:
        return refused
    data = request.get_json() or {}

    parent_id = data.get("parent_id")
    # What a client creates is its own writing: "llm" and "link"
    # nodes are made by the server (create_llm_placeholder, the /link
    # route), whatever node_type a request names.
    node_type = "user"
    privacy_level = data.get("privacy_level", PrivacyLevel.PRIVATE)
    ai_usage = data.get("ai_usage", AIUsage.NONE)
    chunk_interval_ms = data.get("chunk_interval_ms", 300000)  # Default 5 minutes

    # Validate privacy settings
    if not validate_privacy_level(privacy_level):
        return jsonify({"error": f"Invalid privacy_level: {privacy_level}"}), 400
    if not validate_ai_usage(ai_usage):
        return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400
    # No AI means no AI (#665): refused before the entry and the chunk
    # folder exist. Each chunk asks again.
    from backend.utils.recording_ai_usage import recording_refused_response
    refused = recording_refused_response(ai_usage, current_user)
    if refused is not None:
        return refused

    # Race A guard: lock parent and reject if soft-deleted.
    from backend.utils.node_deletion import assert_parent_alive
    err = assert_parent_alive(parent_id)
    if err is not None:
        return err
    # A day's public replies under other people's posts.
    from backend.utils.public_reply_limits import public_reply_refusal
    err = public_reply_refusal(current_user.id, parent_id, privacy_level)
    if err is not None:
        return err
    # This path's recordings wait for their transcript as entries, counted
    # with the uploads (utils/recording_limits).
    from backend.utils.recording_limits import (
        too_many_uploads_response, upload_start_refusal,
    )
    too_many = too_many_uploads_response(current_user.id)
    if too_many is not None:
        return too_many

    if parent_id:
        from backend.utils import circles as cz
        refused = cz.new_reply_refusal(Node.query.get(parent_id),
                                       privacy_level, current_user)
        if refused is not None:
            return refused

    # Generate session ID
    import uuid
    session_id = str(uuid.uuid4())

    # Create placeholder node with streaming mode enabled
    placeholder_text = "[Voice note – streaming transcription in progress]"
    from backend.utils.tokens import approximate_token_count as _atc4
    node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=parent_id,
        node_type=node_type,
        transcription_status='processing',
        upload_activity_at=datetime.utcnow(),
        streaming_transcription=True,
        streaming_session_id=session_id,
        streaming_total_chunks=None,  # Unknown until recording stops
        streaming_completed_chunks=0,
        privacy_level=privacy_level,
        ai_usage=ai_usage,
        token_count=_atc4(placeholder_text),
    )
    if parent_id:
        from backend.utils import circles as cz
        cz.join_reply(node, Node.query.get(parent_id), current_user.id)
    node.set_content(placeholder_text)
    # Counted again under the account's lock right before the insert.
    refused = upload_start_refusal(current_user.id)
    if refused is not None:
        return refused
    db.session.add(node)
    db.session.commit()

    # Create directory for chunk storage
    chunk_dir = storage_path(
        AUDIO_STORAGE_ROOT, "streaming", current_user.id, session_id)
    chunk_dir.mkdir(parents=True, exist_ok=True)

    current_app.logger.info(
        f"Initialized streaming transcription session {session_id} for node {node.id} "
        f"(chunk_interval: {chunk_interval_ms}ms)"
    )

    return jsonify({
        "node_id": node.id,
        "session_id": session_id,
        "sse_url": f"/api/sse/nodes/{node.id}/transcription-stream"
    }), 201


@nodes_bp.route("/<int:node_id>/audio-chunk", methods=["POST"])
@body_limit(MAX_STREAMING_CHUNK_BYTES + FORM_OVERHEAD_BYTES)
@login_required
def upload_audio_chunk(node_id):
    """Upload an audio chunk for streaming transcription.

    Receives an audio chunk from the frontend during recording, stores it,
    and immediately queues it for transcription.

    Expects multipart/form-data with:
    - chunk: audio file blob
    - chunk_index: integer (0-based)
    - session_id: string (from init_streaming_transcription)

    Returns: { "chunk_index": 0, "task_id": "celery-task-id" }

    A chunk of an entry set to None since the recording started (#665)
    is stored and not transcribed: 200 ``{"chunk_index", "status":
    "not_transcribed", "message"}``. Finalize keeps such a recording's
    audio with the entry.
    """
    node = Node.query.get_or_404(node_id)

    # Verify ownership
    if node.user_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403

    # Verify streaming mode
    if not node.streaming_transcription:
        return jsonify({"error": "Node is not in streaming transcription mode"}), 400

    # The limits on one recording (utils/recording_limits), as on the
    # draft path.
    from backend.utils import recording_limits as limits
    if limits.body_too_large(limits.MAX_STREAMING_CHUNK_BYTES):
        return jsonify({"error": "This part of the recording is larger than "
                                 "Loore accepts.",
                        "code": "chunk_too_large"}), 413
    # A recording on this path idle for UPLOAD_COUNTS_FOR
    # takes no more audio.
    if limits.upload_expired(node):
        return jsonify({"error": "This recording has ended.",
                        "code": "recording_expired"}), 410

    # Get form data
    if "chunk" not in request.files:
        return jsonify({"error": "Missing chunk file"}), 400

    chunk_file = request.files["chunk"]
    chunk_index = request.form.get("chunk_index")
    session_id = request.form.get("session_id")

    if chunk_index is None:
        return jsonify({"error": "Missing chunk_index"}), 400
    if not session_id:
        return jsonify({"error": "Missing session_id"}), 400

    try:
        chunk_index = int(chunk_index)
    except ValueError:
        return jsonify({"error": "Invalid chunk_index"}), 400
    if chunk_index < 0:
        return jsonify({"error": "Invalid chunk_index"}), 400
    if (chunk_index * limits.STREAMING_CHUNK_SECONDS
            >= limits.MAX_RECORDED_SECONDS):
        return jsonify({"error": limits.LONGEST_RECORDING_TEXT,
                        "code": "chunk_index_out_of_range"}), 400

    # Verify session ID matches
    if node.streaming_session_id != session_id:
        return jsonify({"error": "Session ID mismatch"}), 400

    # Save chunk to disk (session_id equals the node's own, checked above)
    chunk_dir = storage_path(
        AUDIO_STORAGE_ROOT, "streaming", current_user.id, session_id)
    if not chunk_dir.exists():
        return jsonify({"error": "Streaming session not found"}), 404

    chunk_filename = f"chunk_{chunk_index:04d}.webm"
    chunk_path = chunk_dir / chunk_filename
    import uuid
    staged = chunk_dir / f"upload-{uuid.uuid4().hex}.webm"
    chunk_file.save(staged)
    size = staged.stat().st_size
    if size > limits.MAX_STREAMING_CHUNK_BYTES or (
            limits.stored_bytes(chunk_dir, {chunk_filename,
                                            f"{chunk_filename}.enc"}) + size
            > limits.MAX_STREAMING_SESSION_BYTES):
        staged.unlink(missing_ok=True)
        too_large = size > limits.MAX_STREAMING_CHUNK_BYTES
        return jsonify({
            "error": ("This part of the recording is larger than Loore "
                      "accepts." if too_large else
                      "This recording is larger than Loore accepts."),
            "code": "chunk_too_large" if too_large else "recording_too_large",
        }), 413
    os.replace(staged, chunk_path)
    limits.touch_upload(node.id)

    # Encrypt the audio chunk at rest
    encrypted_path = encrypt_file(str(chunk_path))

    # Create transcript chunk record
    from backend.models import NodeTranscriptChunk

    # Check if chunk already exists (retry scenario)
    existing_chunk = NodeTranscriptChunk.query.filter_by(
        node_id=node_id,
        chunk_index=chunk_index
    ).first()

    if existing_chunk:
        # Update existing chunk if it failed before
        if existing_chunk.status == 'failed':
            existing_chunk.status = 'pending'
            existing_chunk.error = None
            db.session.commit()
            transcript_chunk = existing_chunk
        else:
            return jsonify({
                "message": "Chunk already uploaded",
                "chunk_index": chunk_index,
                "status": existing_chunk.status
            }), 200
    else:
        transcript_chunk = NodeTranscriptChunk(
            node_id=node_id,
            chunk_index=chunk_index,
            status='pending'
        )
        db.session.add(transcript_chunk)
        db.session.commit()

    # No AI means no AI (#665): the entry may have been set to None since
    # the recording started. The chunk stays stored and is not queued.
    from backend.utils.recording_ai_usage import (
        NOT_TRANSCRIBED_TEXT, mark_chunks_not_transcribed, node_may_transcribe,
    )
    if not node_may_transcribe(node):
        mark_chunks_not_transcribed([transcript_chunk])
        db.session.commit()
        current_app.logger.info(
            "Audio chunk %s for node %s stored, not transcribed: AI usage "
            "is None", chunk_index, node_id)
        return jsonify({
            "chunk_index": chunk_index,
            "status": "not_transcribed",
            "message": NOT_TRANSCRIBED_TEXT,
        }), 200

    # Queue transcription task
    from backend.tasks.streaming_transcription import transcribe_chunk

    task = transcribe_chunk.delay(
        node_id=node_id,
        chunk_index=chunk_index,
        chunk_path=encrypted_path
    )

    # Update chunk with task ID
    transcript_chunk.task_id = task.id
    transcript_chunk.status = 'processing'
    db.session.commit()

    current_app.logger.info(
        f"Received audio chunk {chunk_index} for node {node_id}, "
        f"enqueued transcription task {task.id}"
    )

    return jsonify({
        "chunk_index": chunk_index,
        "task_id": task.id,
        "status": "processing"
    }), 202


@nodes_bp.route("/<int:node_id>/finalize-streaming", methods=["POST"])
@login_required
def finalize_streaming_transcription(node_id):
    """Finalize streaming transcription.

    Called when the user stops recording. Assembles all transcribed chunks
    into the final node content.

    Request body:
    {
        "session_id": "unique-session-id",
        "total_chunks": 5  // Total number of chunks sent
    }

    Returns: Node info with assembled transcript
    """
    node = Node.query.get_or_404(node_id)

    # Verify ownership
    if node.user_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403

    # Verify streaming mode
    if not node.streaming_transcription:
        return jsonify({"error": "Node is not in streaming transcription mode"}), 400

    data = request.get_json() or {}
    session_id = data.get("session_id")
    total_chunks = data.get("total_chunks")

    if not session_id:
        return jsonify({"error": "Missing session_id"}), 400
    if total_chunks is None:
        return jsonify({"error": "Missing total_chunks"}), 400

    # Verify session ID matches
    if node.streaming_session_id != session_id:
        return jsonify({"error": "Session ID mismatch"}), 400

    # Update total chunks now that we know the final count
    node.streaming_total_chunks = total_chunks
    db.session.commit()

    # Queue finalization task
    from backend.tasks.streaming_transcription import finalize_streaming

    task = finalize_streaming.delay(
        node_id=node_id,
        session_id=session_id,
        total_chunks=total_chunks
    )

    current_app.logger.info(
        f"Finalizing streaming transcription for node {node_id}, "
        f"total_chunks: {total_chunks}, task: {task.id}"
    )

    return jsonify({
        "message": "Finalization started",
        "task_id": task.id,
        "node_id": node_id,
        "total_chunks": total_chunks
    }), 202


@nodes_bp.route("/<int:node_id>/streaming-status", methods=["GET"])
@login_required
def get_streaming_status(node_id):
    """Get the current streaming transcription status for a node.

    Returns status of all chunks and overall transcription progress.
    """
    # Owner only, admins included; anyone else gets the missing-node 404.
    node = Node.query.get(node_id)
    if node is None or node.user_id != current_user.id:
        return _node_not_found()

    if not node.streaming_transcription:
        return jsonify({"error": "Node is not in streaming transcription mode"}), 400

    # Get all chunks
    from backend.models import NodeTranscriptChunk

    chunks = NodeTranscriptChunk.query.filter_by(node_id=node_id).order_by(
        NodeTranscriptChunk.chunk_index
    ).all()

    chunk_statuses = [{
        "chunk_index": c.chunk_index,
        "status": c.status,
        "text": c.text if c.status == 'completed' else None,
        "error": c.error if c.status == 'failed' else None
    } for c in chunks]

    completed_count = sum(1 for c in chunks if c.status == 'completed')
    failed_count = sum(1 for c in chunks if c.status == 'failed')

    response = jsonify({
        "node_id": node_id,
        "session_id": node.streaming_session_id,
        "transcription_status": node.transcription_status,
        "streaming_transcription": node.streaming_transcription,
        "total_chunks": node.streaming_total_chunks,
        "completed_chunks": completed_count,
        "failed_chunks": failed_count,
        "chunks": chunk_statuses,
        "content": node.get_content() if node.transcription_status == 'completed' else None
    })
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


# ---------------------------------------------------------------------------
# Pin / Unpin endpoints
# ---------------------------------------------------------------------------


@nodes_bp.route("/<int:node_id>/pin", methods=["POST"])
@login_required
def pin_node(node_id):
    """Pin a node to the current user's Log."""
    node = Node.query.get_or_404(node_id)

    owner_id = node.human_owner_id or node.user_id
    if owner_id != current_user.id:
        return jsonify({"error": "Only the owner can pin this node"}), 403

    if node.privacy_level == "private":
        return jsonify({"error": "Cannot pin a private node"}), 400

    if node.pinned_at is not None:
        return jsonify({"error": "Node is already pinned"}), 400

    node.pinned_at = datetime.utcnow()
    node.pinned_by = current_user.id
    db.session.commit()

    return jsonify({
        "message": "Node pinned",
        "pinned_at": iso_utc(node.pinned_at)
    }), 200


@nodes_bp.route("/<int:node_id>/pin", methods=["DELETE"])
@login_required
def unpin_node(node_id):
    """Unpin a node from the current user's profile."""
    node = Node.query.get_or_404(node_id)

    owner_id = node.human_owner_id or node.user_id
    if owner_id != current_user.id:
        return jsonify({"error": "Only the owner can unpin this node"}), 403

    node.pinned_at = None
    node.pinned_by = None
    db.session.commit()

    return jsonify({"message": "Node unpinned"}), 200


# ---------------------------------------------------------------------------
# Thread name (Log card label)
# ---------------------------------------------------------------------------

THREAD_NAME_MAX_LEN = 120


@nodes_bp.route("/<int:node_id>/thread-name", methods=["PUT"])
@login_required
def set_thread_name(node_id):
    """Name a thread for the Log. Body: {"thread_name": "..."}.

    The name is a Thread row keyed by the ROOT node (the Log card's
    thread_root_id); naming a reply is rejected. Empty or whitespace-only
    clears the name (deletes the row) so the card falls back to the
    entry's own first-line title.

    The node row itself is never written, so a rename does not bump the
    root's updated_at — that timestamp drives the Log's "newest node"
    jump and the profile freshness gates, and a label is not new writing.
    """
    node = Node.query.get_or_404(node_id)

    owner_id = node.human_owner_id or node.user_id
    if owner_id != current_user.id:
        return jsonify({"error": "Only the owner can rename this thread"}), 403

    if node.parent_id is not None:
        return jsonify({"error": "Only a thread root can be named"}), 400

    data = request.get_json(silent=True) or {}
    raw = data.get("thread_name")
    if raw is not None and not isinstance(raw, str):
        return jsonify({"error": "thread_name must be a string"}), 400
    name = (raw or "").strip() or None
    if name is not None and len(name) > THREAD_NAME_MAX_LEN:
        return jsonify({
            "error": f"Thread name is limited to {THREAD_NAME_MAX_LEN} characters",
            "max_length": THREAD_NAME_MAX_LEN,
        }), 400

    row = db.session.get(Thread, node.id)
    if name is None:
        if row is not None:
            db.session.delete(row)
    else:
        if row is None:
            row = Thread(root_node_id=node.id)
            db.session.add(row)
        row.set_name(name)
    db.session.commit()

    return jsonify({"thread_name": name}), 200


@nodes_bp.route("/<int:node_id>/delete-impact", methods=["GET"])
@login_required
def delete_impact(node_id):
    """What soft-deleting this node would leave behind, for the dialog.

    Query: `delete_descendants` as for DELETE. Returns
    `orphaned_system_prompt_id`: the thread root's id when the delete
    would leave the session with only its system prompt alive (so the
    dialog can offer deleting the prompt too), else null.
    """
    from backend.utils.node_deletion import orphaned_system_prompt_id

    raw = request.args.get("delete_descendants")
    with_descendants = str(raw).lower() in ("true", "1", "yes")

    node = Node.query.get_or_404(node_id)
    if not can_user_edit_node(node, current_user.id):
        return jsonify({"error": "Not authorized"}), 403

    return jsonify({
        "orphaned_system_prompt_id": orphaned_system_prompt_id(
            node, current_user.id, with_descendants=with_descendants,
        ),
    }), 200


@nodes_bp.route("/<int:node_id>", methods=["DELETE"])
@login_required
def delete_node(node_id):
    """Soft-delete a node (and editable descendants if requested).

    Sets `deleted_at` rather than removing rows. The Celery cleanup task
    finalizes purge after SOFT_DELETE_GRACE_DAYS (see
    backend/tasks/node_cleanup.py).

    Flags (query string or JSON body): `delete_descendants`, and
    `delete_orphaned_prompt` — also tombstone the thread's system-prompt
    root if this delete leaves nothing alive under it.
    """
    from backend.constants import SOFT_DELETE_GRACE_DAYS
    from backend.utils.node_deletion import (
        soft_delete_node, prompt_root_of, soft_delete_session_if_empty,
    )

    body = request.get_json(silent=True) or {}

    def flag(name):
        raw = request.args.get(name) or body.get(name)
        return str(raw).lower() in ("true", "1", "yes")

    with_descendants = flag("delete_descendants")
    # The dialog's "delete the system prompt too" answer. Checked again
    # here under the root's row lock rather than trusted from the
    # delete-impact call: an entry added between that call and this one
    # (another device, the Voice chain) keeps the session.
    delete_orphaned_prompt = flag("delete_orphaned_prompt")

    # Pre-lock 403 short-circuit — cheap and avoids holding a row lock to
    # tell an unauthorized client they can't delete.
    pre = Node.query.get_or_404(node_id)
    if not can_user_edit_node(pre, current_user.id):
        return jsonify({"error": "Not authorized"}), 403

    try:
        # Lock the prompt root first (root, then subtree — the same order
        # as every other walk), so no entry can be inserted under it
        # while we decide whether it is left empty.
        prompt_root = (
            prompt_root_of(pre, current_user.id, lock=True)
            if delete_orphaned_prompt else None
        )
        deleted = soft_delete_node(
            node_id, current_user.id, with_descendants=with_descendants,
        )
        if deleted is None:
            # Concurrent purge or permission flip between the pre-check and
            # the locking re-fetch.
            db.session.rollback()
            return jsonify({"error": "Not found or not authorized"}), 404
        # Every node this request tombstones: the target, the descendants
        # the cascade took, and the prompt root when it goes with them.
        gone_ids = list(deleted.ids)
        pinned_ids = list(deleted.pinned_ids)
        orphaned_prompt_deleted = None
        session_gone = (
            soft_delete_session_if_empty(prompt_root, current_user.id)
            if prompt_root is not None else None
        )
        if session_gone is not None:
            orphaned_prompt_deleted = prompt_root.id
            gone_ids += session_gone.ids
            pinned_ids += session_gone.pinned_ids
        # Deleting a published share's public node via the node UI must
        # reconcile the ShareDraft — otherwise the Share page keeps saying
        # "published" and links a tombstone (#228). Deleting IS revoking.
        from backend.models import ShareDraft
        from datetime import datetime as _dt
        stale = ShareDraft.query.filter_by(
            public_node_id=node_id, user_id=current_user.id).filter(
            ShareDraft.status.in_(("published", "circles"))).all()
        for share in stale:
            share.status = "revoked"
            share.revoked_at = _dt.utcnow()
            # Pointer kept: republishing unchanged content undeletes this
            # node (identity follows content).
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Error soft-deleting node %s: %s",
                                     node_id, describe_exception(e))
        return jsonify({"error": "Error deleting node"}), 500

    # The delete is committed: from here on the answer is 200 whatever
    # happens, or the client keeps a card for a node that is gone.
    # Public pages are cached server-side and must stop being served
    # now. invalidate_deleted never raises; it logs its own failures.
    from backend.utils.public_cache import invalidate_deleted
    invalidate_deleted(node_id, gone_ids)
    return jsonify({
        "scheduled": len(gone_ids),
        "grace_days": SOFT_DELETE_GRACE_DAYS,
        # The session root's id when `delete_orphaned_prompt` took it
        # too, else null — the client then knows the thread is gone.
        "orphaned_prompt_deleted": orphaned_prompt_deleted,
        # Pinned nodes this delete took: each is a Log card of its
        # own (a reply pinned under the target, possibly in someone
        # else's thread; the prompt root when it was pinned), so the
        # Log drops those cards too.
        "deleted_pinned_ids": pinned_ids,
    }), 200


@nodes_bp.route("/<int:node_id>/tts-chapters", methods=["GET"])
@login_required
def get_tts_chapters(node_id):
    """Chapter list for a node's generated TTS audio (#145).

    Built from persisted TTSChunk rows: each chapter is the first chunk
    of a markdown section, with its cumulative start time (sum of prior
    chunk durations) so the player can jump within the merged file and
    map chapters onto the chunked queue alike.
    """
    node = _visible_node(node_id)
    if node is None:
        return _node_not_found()

    from backend.models import TTSChunk
    from backend.utils.audio_processing import tts_chapters
    chunks = TTSChunk.query.filter_by(node_id=node_id).order_by(
        TTSChunk.chunk_index).all()
    return jsonify({"chapters": tts_chapters(chunks)}), 200
