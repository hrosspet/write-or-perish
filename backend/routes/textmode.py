from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from backend.utils.error_privacy import describe_exception
from backend.models import Node
from backend.extensions import db
from backend.utils import send_once
from backend.utils.circles import audience_set_fields, circles_enabled
from backend.utils.serialization import serialize_node_status
from backend.utils.timefmt import iso_utc
from backend.utils.cohort import by_loore_fields
from backend.utils.tool_meta import tool_calls_meta_for
from backend.utils.placeholders import UserExportValidationError
from backend.utils.thread_size import ThreadTooLong, reply_skipped_fields
from backend.utils.llm_nodes import (
    TooManyReplies,
    ai_usage_refused_response, auto_generate_refusal, create_llm_placeholder,
    pick_model_for_generation, read_only_model_refusal,
    read_only_model_response, reply_ai_usage, reply_refusal,
)
from backend.utils.session_helpers import (
    attach_agentic_prompt_under, create_agentic_root,
)
from backend.utils.request_size import LONG_TEXT_MAX_BODY_BYTES, body_limit
from backend.utils.privacy import (
    can_user_see_node_or_placeholder, validate_ai_usage,
    validate_privacy_level,
)

textmode_bp = Blueprint("textmode", __name__)

PROMPT_KEY = 'textmode'

# Who can read a level, from fewest to most people; an unknown level
# counts as private.
_VISIBILITY = {"private": 0, "circles": 1, "public": 2}


def _serialize_message(node, viewer_id):
    """Serialize a node as a conversation message for *viewer_id*.

    A deleted node, or one the viewer cannot access, comes back as the
    thread view shows it (serialize_node_status): the deleted placeholder
    or the inaccessible stub, with no content. An AI reply's
    tool_calls_meta is in full for its owner only
    (utils/tool_meta.tool_calls_meta_for)."""
    is_llm = node.node_type == "llm" or node.llm_model is not None
    status = serialize_node_status(node, viewer_id)
    if status is not None:
        msg = dict(status, content=None)
        if status.get("deleted"):
            msg["role"] = "assistant" if is_llm else "user"
        return msg
    msg = {
        "id": node.id,
        "role": "assistant" if is_llm else "user",
        "content": node.get_content(),
        "created_at": iso_utc(node.created_at),
        "llm_model": node.llm_model,
        # A message Loore prepared: labelled Loore's (utils/cohort).
        **by_loore_fields(node),
        "llm_task_status": node.llm_task_status,
    }
    if is_llm and node.tool_calls_meta_stored:
        meta = tool_calls_meta_for(node, viewer_id)
        if meta:
            msg["tool_calls_meta"] = meta
    return msg


def _saved_before(entry, data, **ids):
    """The answer for a message that an earlier request of the same press
    of Send saved as *entry* (utils/send_once): the ids that request
    answered, and its reply, made now if it ended before that."""
    from backend.utils.node_split import split_chain_tip
    tip = split_chain_tip(entry)
    response = {**ids, "user_node_id": entry.id, "tip_id": tip.id,
                **audience_set_fields(entry)}
    if data.get("auto_generate", True):
        response.update(
            send_once.reply_to_saved_entry(tip, data.get("model")))
    return jsonify(response), 202


@textmode_bp.route("/start", methods=["POST"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@login_required
def start_conversation():
    """
    Start a new conversation.
    Body: { content: string, model?: string, ai_usage?: string, privacy_level?: string,
            send_key?: string }

    Content above the per-node cap is saved as a chain of parts under the
    system node. `user_node_id` is the first part and `tip_id` the last,
    where the reply goes (the same id for an entry that wasn't split).
    """
    data = request.get_json() or {}
    content = data.get("content")
    model_id = data.get("model")
    ai_usage = data.get("ai_usage") or current_user.default_ai_usage
    privacy_level = (
        data.get("privacy_level")
        or getattr(current_user, "default_privacy_level", None)
        or "private"
    )
    # Optional: skip the LLM placeholder, creating only the system
    # + user nodes. Lets callers attach the agentic prompt without
    # committing to an immediate LLM reply (Agentic Reply ON +
    # Auto-generate OFF on the Write New Entry modal). Default true
    # preserves the existing always-generates behavior.
    auto_generate = data.get("auto_generate", True)

    if not content or not content.strip():
        return jsonify({"error": "Content is required"}), 400

    # Send pressed again after a lost answer: the thread is there already.
    send_key, saved = send_once.begin(data, agentic=True)
    if saved is not None:
        return _saved_before(saved, data, conversation_id=saved.parent_id)

    # The shared list of levels (#588): this route kept its own, which
    # accepted "anonymous" (not a level) and refused "circles". That one it
    # still refuses where Circles is off.
    if (not validate_privacy_level(privacy_level)
            or (privacy_level == "circles"
                and not circles_enabled(current_user))):
        return jsonify({"error": f"Invalid privacy_level: {privacy_level}"}), 400
    # A public entry quotes only public nodes (Peter, 2026-11-12).
    if privacy_level == "public":
        from backend.utils.publish_quotes import publish_refusal
        refusal = publish_refusal(content, current_user.id)
        if refusal is not None:
            return refusal

    if not validate_ai_usage(ai_usage):
        return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400

    # A public (or circles) thread gets no automatic reply (Peter,
    # 2026-11-12): the entry is written, the reply is skipped and the
    # answer says why, like the spend cap below.
    auto_off = auto_generate_refusal(privacy_level=privacy_level) \
        if auto_generate else None
    if auto_off is not None:
        auto_generate = False

    # /textmode/start exists specifically to start an agentic text
    # conversation (system prompt attached + LLM response fired). An
    # ai_usage of 'none' contradicts that intent — the frontend is
    # expected to pick a different endpoint (/nodes/) in that case.
    if ai_usage == 'none':
        return ai_usage_refused_response()

    if not model_id:
        # /textmode/start has no parent — ancestry is empty, so the
        # helper falls through to user.preferred_model, then DEFAULT.
        model_id = pick_model_for_generation(None, current_user)

    if model_id not in current_app.config["SUPPORTED_MODELS"]:
        return jsonify({"error": f"Unsupported model: {model_id}"}), 400

    # A new thread is never a read: a read-only model is refused before
    # anything is written, never swapped for another.
    if auto_generate:
        refused = read_only_model_refusal(model_id)
        if refused is not None:
            return read_only_model_response(refused)

    # 1. System node with the textmode prompt: Public only for a Public
    # entry of an account whose default is Public
    # (session_helpers.prompt_entry_privacy).
    system_node = create_agentic_root(
        current_user.id, PROMPT_KEY, privacy_level, ai_usage)
    # Started from the Glean card (#435): every turn offers Glean.
    from backend.utils.glean import stamp_glean_entry
    stamp_glean_entry(system_node, current_user, data.get("entry"))

    # 2. User message node. Content above the per-node cap is split into
    # a serial chain of parts (the first keeps this node's id), as
    # POST /nodes/ and save-as-node do; the reply goes under the last
    # part, the tip, so its context reads the whole entry.
    from backend.utils.tokens import approximate_token_count
    from backend.utils.node_split import (
        split_text_at_cap, split_node_into_chain,
    )
    segments = split_text_at_cap(content)
    user_node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=system_node.id,
        node_type="user",
        privacy_level=privacy_level,
        ai_usage=ai_usage,
        token_count=approximate_token_count(segments[0]),
        send_key=send_key,
    )
    user_node.set_content(segments[0])
    if privacy_level == "public":
        # A public entry is what the public listings show for its thread
        # (utils/public_threads): the top of the thread under a private
        # prompt root, the root's card under a public one. It gets its
        # permalink slug at birth, as a typed public root does (POST
        # /nodes/, #228).
        from backend.utils.slugs import generate_unique_public_slug
        user_node.public_slug = generate_unique_public_slug(
            current_user.id, segments[0])
    db.session.add(user_node)
    db.session.flush()
    parts = split_node_into_chain(user_node, segments=segments)
    tip_node = parts[-1] if parts else user_node
    made = {
        "conversation_id": system_node.id,
        "user_node_id": user_node.id,
        "tip_id": tip_node.id,
        **audience_set_fields(user_node),
    }

    # Spend cap: keep the system + user nodes (the user's writing is never
    # blocked), but skip the LLM placeholder and signal the frontend to show
    # the cap banner. Handled inline (not via the chokepoint's 402) so the
    # committed nodes aren't rolled back and the UI lands on the new thread.
    from backend.utils.spend import spend_capped_fields, user_is_capped
    if auto_generate and user_is_capped(current_user):
        db.session.commit()
        return jsonify({
            **made,
            **spend_capped_fields(current_user),
        }), 202
    # Payments on and no AI replies for this account (#438): the same
    # stance, the writing is kept and only the reply is skipped.
    from backend.utils.subscriptions import subscription_required_fields
    skipped = subscription_required_fields(current_user)
    if auto_generate and skipped:
        db.session.commit()
        return jsonify({
            **made,
            **skipped,
        }), 202

    # 3. Placeholder LLM node and enqueue task — unless the caller
    # explicitly opted out (Agentic Reply ON + Auto-generate OFF).
    if auto_generate:
        # A refused {user_export} (malformed, or uncapped on a non-Pro
        # plan) skips only the reply: the system + user nodes are kept,
        # like the spend-cap branch above, and the message travels as
        # `llm_error` for the frontend to toast. Before this, the error
        # escaped as a 500 and the entry was rolled back.
        try:
            llm_node, task_id = create_llm_placeholder(
                tip_node.id, model_id, current_user.id,
                ai_usage=ai_usage,
                source_mode='textmode',
            )
        except UserExportValidationError as e:
            db.session.commit()
            # The message goes to the user as llm_error; the log keeps the
            # type (the message can quote their placeholder keys)
            current_app.logger.warning(
                "textmode/start: LLM reply skipped for node %s: %s",
                user_node.id, describe_exception(e))
            return jsonify({
                **made,
                "llm_error": str(e),
            }), 202
        except (ThreadTooLong, TooManyReplies) as e:
            # A first entry so large that its reply's prompt is over the
            # limit (#648), or the account's replies in progress at their
            # bound: the entry is kept, the reply skipped.
            db.session.commit()
            return jsonify({
                **made,
                **reply_skipped_fields(e),
            }), 202
        db.session.commit()
        return jsonify({
            **made,
            "llm_node_id": llm_node.id,
            "task_id": task_id,
        }), 202

    db.session.commit()
    response = made
    if auto_off is not None:
        response.update(llm_error=auto_off.message,
                        llm_error_code=auto_off.code)
    return jsonify(response), 202


@textmode_bp.route("/<int:conversation_id>/message", methods=["POST"])
@login_required
def add_message(conversation_id):
    """
    Add a message to an existing conversation.
    Body: { content: string, parent_id: int, model?: string }
    """
    data = request.get_json() or {}
    content = data.get("content")
    model_id = data.get("model")
    parent_id = data.get("parent_id")
    if not content or not content.strip():
        return jsonify({"error": "Content is required"}), 400
    from backend.utils.node_split import NODE_CHAR_CAP
    if len(content) > NODE_CHAR_CAP:
        return jsonify({
            "error": (
                f"Content exceeds the {NODE_CHAR_CAP:,}-character "
                f"per-entry limit."
            ),
            "char_cap": NODE_CHAR_CAP,
        }), 422
    if not parent_id:
        return jsonify({"error": "parent_id is required"}), 400

    system_node = Node.query.get_or_404(conversation_id)
    if system_node.user_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403

    last_node = Node.query.get(parent_id)
    if not last_node or last_node.human_owner_id != current_user.id:
        return jsonify({"error": "Invalid parent_id"}), 400

    if not model_id:
        # Walks ancestry from last_node → user.preferred_model → DEFAULT.
        model_id = pick_model_for_generation(last_node, current_user)

    if model_id not in current_app.config["SUPPORTED_MODELS"]:
        return jsonify({"error": f"Unsupported model: {model_id}"}), 400

    # Verify parent_id is a descendant of conversation_id.
    # Cycle-safe: bail out if we revisit a node or exceed a sane hop limit.
    ancestor = last_node
    is_descendant = False
    visited = set()
    MAX_HOPS = 1000
    for _ in range(MAX_HOPS):
        if ancestor is None or ancestor.id in visited:
            break
        visited.add(ancestor.id)
        if ancestor.id == system_node.id:
            is_descendant = True
            break
        ancestor = Node.query.get(ancestor.parent_id) if ancestor.parent_id else None
    if not is_descendant:
        return jsonify({"error": "parent_id does not belong to this conversation"}), 400

    ai_usage = reply_ai_usage(last_node, current_user)
    privacy_level = last_node.privacy_level or "private"
    # The reply is automatic: none in a public (or circles) thread. The
    # message is written and the answer says why (Peter, 2026-11-12).
    auto_off = auto_generate_refusal(last_node)

    # A message under a public node is public: it quotes only public
    # nodes (Peter, 2026-11-12).
    if privacy_level == "public":
        from backend.utils.publish_quotes import publish_refusal
        refusal = publish_refusal(content, current_user.id)
        if refusal is not None:
            return refusal
        # A day's public replies under other people's posts.
        from backend.utils.public_reply_limits import public_reply_refusal
        refusal = public_reply_refusal(
            current_user.id, last_node.id, privacy_level)
        if refusal is not None:
            return refusal

    # This route always replies: refused before the message is written
    # when the thread (or the message's own setting) keeps AI out.
    refused = reply_refusal(last_node, current_user.id, ai_usage)
    if refused is not None:
        return ai_usage_refused_response(refused)
    refused = read_only_model_refusal(model_id, last_node, new_entry=True)
    if refused is not None:
        return read_only_model_response(refused)

    # Create user message node
    from backend.utils.tokens import approximate_token_count
    user_node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=last_node.id,
        node_type="user",
        privacy_level=privacy_level,
        ai_usage=ai_usage,
        token_count=approximate_token_count(content),
    )
    user_node.set_content(content)
    db.session.add(user_node)
    db.session.flush()

    # Payments on and no AI replies for this account (#438): the message
    # is kept, the reply skipped, as /start does.
    from backend.utils.subscriptions import subscription_required_fields
    skipped = subscription_required_fields(current_user)
    if skipped:
        db.session.commit()
        return jsonify({"user_node_id": user_node.id, **skipped}), 202

    if auto_off is not None:
        db.session.commit()
        return jsonify({
            "user_node_id": user_node.id,
            "llm_error": auto_off.message,
            "llm_error_code": auto_off.code,
        }), 202

    # Create placeholder LLM node and enqueue task. Same stance as
    # /start: a refused {user_export} keeps the message, skips the reply.
    try:
        llm_node, task_id = create_llm_placeholder(
            user_node.id, model_id, current_user.id,
            ai_usage=ai_usage,
            source_mode='textmode',
        )
    except UserExportValidationError as e:
        db.session.commit()
        current_app.logger.warning(
            "textmode/message: LLM reply skipped for node %s: %s",
            user_node.id, describe_exception(e))
        return jsonify({
            "user_node_id": user_node.id,
            "llm_error": str(e),
        }), 202
    except (ThreadTooLong, TooManyReplies) as e:
        # The thread's next prompt would be over the limit (#648), or the
        # account's replies in progress are at their bound: the message is
        # kept, the reply skipped.
        db.session.commit()
        return jsonify({
            "user_node_id": user_node.id,
            **reply_skipped_fields(e),
        }), 202

    return jsonify({
        "user_node_id": user_node.id,
        "llm_node_id": llm_node.id,
        "task_id": task_id,
    }), 202


@textmode_bp.route("/from-node/<int:node_id>", methods=["GET"])
@login_required
def get_conversation_from_node(node_id):
    """Walk UP from node_id to collect the ancestor chain, then return it
    in chronological order. The root (system node) is excluded from messages
    but returned as conversation_id so the frontend can append new messages."""
    node = Node.query.get_or_404(node_id)
    if node.human_owner_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    # A deleted node is not found, as in GET /api/nodes/<id>.
    if node.deleted_at is not None:
        return jsonify({"error": "Node not found"}), 404

    # Collect ancestor chain (including target node, excluding root).
    # Cycle-safe: stop if we revisit a node or exceed a sane hop limit.
    # The chain ends below the first ancestor the user cannot see, so the
    # response never carries content that is not theirs to read. A deleted
    # ancestor they could see before is a placeholder without content, and
    # so is one hidden with its owner's deleted account (#269): the walk
    # passes through it as through any placeholder, as the reply context
    # does (llm_completion._load_node_chain) and as after the purge. The
    # start node is the user's own, so it is never hidden from them.
    chain = []
    current = node
    visited = set()
    MAX_HOPS = 1000
    for _ in range(MAX_HOPS):
        if current is None or current.id in visited:
            break
        if not can_user_see_node_or_placeholder(current, current_user.id):
            break
        visited.add(current.id)
        chain.append(current)
        if current.parent_id is None:
            break
        current = Node.query.get(current.parent_id)

    if not chain:
        return jsonify({"error": "Unable to resolve conversation chain"}), 404

    # Last element is the root (system node)
    root = chain[-1]
    # Reverse to chronological, skip root
    chain.reverse()
    messages = [_serialize_message(n, current_user.id)
                for n in chain if n.id != root.id]

    return jsonify({
        "conversation_id": root.id,
        "messages": messages,
    }), 200


@textmode_bp.route("/from-node/<int:node_id>", methods=["POST"])
@login_required
def continue_from_node(node_id):
    """A Text-mode message under *node_id*: the user's message and, unless
    auto_generate is off, its reply. When no agentic prompt sits above the
    node the textmode prompt is attached under it first and the message
    hangs under that, so the thread is an agentic session from here
    (tools, artifacts, mode notes); inside an agentic thread nothing is
    added, nor for a message that joins a shared thread (Circles, below).
    The text counterpart of POST /voice/from-node.

    Body: { content: string, model?: string, auto_generate?: bool,
            ai_usage?: string, privacy_level?: string,
            send_key?: string (docs/SEND-ONCE.md) }.
    Privacy is the one the reply form sent, whatever the node's level
    is now (Peter, 2026-11-24: "The privacy form is clear and it should
    be adhered to"): a form that still shows Private after the node was
    made public in another tab saves a private message. A client that
    sends none (an installed iPhone build, a page loaded earlier) gets
    the node's, as before (``message_level``: every check below reads
    that one variable). The prompt node attached under the node is
    Public only when the message and the node are Public and the
    account's default level is Public, else Private
    (session_helpers.prompt_entry_privacy, given the more private of the
    node's level and the message's), so nobody sees a prompt node whose
    message they cannot read. An automatic reply follows the message's
    level: none to a public or circles message, one to a private message
    also under a public node (a private branch under a public node is
    not a shared thread, #644). AI usage is the one the reply form sent,
    else the thread's with the read looked through (reply_ai_usage,
    #362): a read reply is 'chat' for the tweets it quotes, which says
    nothing about what the user writes under it.

    Circles: the message follows the reply rules of a typed reply
    (POST /nodes/) and a recorded one (save-as-node). Under a shared node
    it is "circles"; in someone else's shared thread it is never
    Everyone, and not "circles" where the thread is closed to the writer
    or in their own Only-me branch (circles.new_reply_refusal, before
    anything is written). A "circles" message under a node of a shared
    thread joins the thread (circles.join_reply) and hangs directly under
    the node, where the thread's people read it: no Text-mode prompt is
    added between, since a prompt node is never read by them
    (attach_agentic_prompt_under) and a message under it would not be
    either. Such a message gets no automatic reply anyway (a shared
    thread), and it quotes only what the thread's people can read
    (publish_quotes.circle_share_refusal).

    The one caller today is the reply box under a read reply (#323): a
    conversation about the picks says a lot about what the user is
    oriented toward, and this is what lets the assistant record it in
    their intentions and memory. The read itself never runs under the
    agentic prompt (llm_completion strips it on read turns).
    """
    node = Node.query.get_or_404(node_id)
    if node.human_owner_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    data = request.get_json() or {}
    # Send pressed again after a lost answer: the message is there already.
    send_key, saved = send_once.begin(data, place=node_id, agentic=True)
    if saved is not None:
        return _saved_before(
            saved, data,
            prompt_node_id=send_once.agentic_root_id(saved, node_id))
    # Nothing is written under a deleted node (410), as in POST /nodes/;
    # the row is locked against a delete that is under way. Only under a
    # node the user can open, the parent check of the other reply routes
    # (assert_parent_alive runs parent_visibility_error): a node of theirs
    # in a shared thread that is closed to them gets the same 404.
    from backend.utils.node_deletion import assert_parent_alive
    err = assert_parent_alive(node_id)
    if err is not None:
        return err

    content = data.get("content")
    if not content or not content.strip():
        return jsonify({"error": "Content is required"}), 400
    from backend.utils.node_split import NODE_CHAR_CAP
    if len(content) > NODE_CHAR_CAP:
        return jsonify({
            "error": (
                f"Content exceeds the {NODE_CHAR_CAP:,}-character "
                f"per-entry limit."
            ),
            "char_cap": NODE_CHAR_CAP,
        }), 422

    ai_usage = data.get("ai_usage") or reply_ai_usage(node, current_user)
    if not validate_ai_usage(ai_usage):
        return jsonify({"error": f"Invalid ai_usage: {ai_usage}"}), 400
    if ai_usage == 'none':
        return ai_usage_refused_response()
    # The level the message is stored with: the form's, else the node's.
    # The reply rules, the quote rule, the automatic reply and the prompt
    # node all read this one variable.
    node_privacy = node.privacy_level or "private"
    message_level = node_privacy
    if data.get("privacy_level") is not None:
        message_level = data["privacy_level"]
        if (not isinstance(message_level, str)
                or not validate_privacy_level(message_level)):
            return jsonify(
                {"error": f"Invalid privacy_level: {message_level}"}), 400
    # The prompt node is no more visible than the node or the message.
    prompt_privacy = min(node_privacy, message_level,
                         key=lambda level: _VISIBILITY.get(level, 0))
    # Typed replies under a Glean follow the Circles reply rules, as a
    # typed or recorded reply does; refused before anything is written.
    from backend.utils import circles as cz
    refused = cz.new_reply_refusal(node, message_level, current_user)
    if refused is not None:
        return refused
    # A public message quotes only public nodes (Peter, 2026-11-12).
    if message_level == "public":
        from backend.utils.publish_quotes import publish_refusal
        refusal = publish_refusal(content, current_user.id)
        if refusal is not None:
            return refusal
        # A day's public replies under other people's posts.
        from backend.utils.public_reply_limits import public_reply_refusal
        refusal = public_reply_refusal(
            current_user.id, node.id, message_level)
        if refusal is not None:
            return refusal
    auto_generate = bool(data.get("auto_generate", True))
    # No automatic reply to a public (or circles) message: the message is
    # written, the answer says why (Peter, 2026-11-12). The reply would
    # answer the message, so its level decides, as in save-as-node; with
    # no level sent it is the node's.
    auto_off = None
    if auto_generate:
        auto_off = auto_generate_refusal(privacy_level=message_level)
    if auto_off is not None:
        auto_generate = False
    if auto_generate:
        # The reply would read the thread above *node*: refused before
        # anything is written when a node there keeps AI out.
        refused = reply_refusal(node, current_user.id, ai_usage)
        if refused is not None:
            return ai_usage_refused_response(refused)

    model_id = data.get("model")
    if not model_id:
        model_id = pick_model_for_generation(node, current_user)
    if model_id not in current_app.config["SUPPORTED_MODELS"]:
        return jsonify({"error": f"Unsupported model: {model_id}"}), 400
    if auto_generate:
        # The reply answers the new message: under a read reply that is a
        # chat turn, which a read-only model may not run. Refused before
        # anything is written.
        refused = read_only_model_refusal(model_id, node, new_entry=True)
        if refused is not None:
            return read_only_model_response(refused)

    from backend.utils.tokens import approximate_token_count
    user_node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=node.id,
        node_type="user",
        privacy_level=message_level,
        ai_usage=ai_usage,
        token_count=approximate_token_count(content),
        send_key=send_key,
    )
    # Circles: a message into a shared thread joins its audience (the
    # explicit act) and stays directly under the node, where the thread's
    # people read it. Any other message goes under the Text-mode prompt
    # when no agentic prompt sits above the node.
    joined = cz.join_reply(user_node, node, current_user.id)
    prompt_node = None
    if not joined:
        prompt_node = attach_agentic_prompt_under(
            node, current_user.id, PROMPT_KEY, prompt_privacy, ai_usage)
        if prompt_node is not None:
            user_node.parent_id = prompt_node.id
    user_node.set_content(content)
    db.session.add(user_node)
    db.session.flush()
    # A message that joined a shared thread quotes only nodes all of the
    # thread's people can read (Peter, 2026-11-12), as a typed or recorded
    # reply there does. Nothing is saved otherwise.
    if joined:
        from backend.utils.publish_quotes import circle_share_refusal
        refusal = circle_share_refusal(
            [(user_node, content, set(), None)], current_user.id)
        if refusal is not None:
            db.session.rollback()
            return refusal

    response = {
        "prompt_node_id": prompt_node.id if prompt_node is not None else None,
        "user_node_id": user_node.id,
        **audience_set_fields(user_node),
    }
    if auto_off is not None:
        response.update(llm_error=auto_off.message,
                        llm_error_code=auto_off.code)
    # Spend cap and a refused {user_export}: the message is kept, only
    # the reply is skipped — the same stance as /start and /message.
    from backend.utils.spend import spend_capped_fields, user_is_capped
    if auto_generate and user_is_capped(current_user):
        db.session.commit()
        response.update(spend_capped_fields(current_user))
        return jsonify(response), 202
    from backend.utils.subscriptions import subscription_required_fields
    skipped = subscription_required_fields(current_user)
    if auto_generate and skipped:
        db.session.commit()
        response.update(skipped)
        return jsonify(response), 202
    if auto_generate:
        try:
            llm_node, task_id = create_llm_placeholder(
                user_node.id, model_id, current_user.id,
                ai_usage=ai_usage,
                source_mode='textmode',
            )
        except UserExportValidationError as e:
            db.session.commit()
            current_app.logger.warning(
                "textmode/from-node: LLM reply skipped for node %s: %s",
                user_node.id, describe_exception(e))
            response["llm_error"] = str(e)
            return jsonify(response), 202
        except (ThreadTooLong, TooManyReplies) as e:
            # Over the limit (#648), or the account's replies in progress
            # at their bound: the message is kept, the reply skipped.
            db.session.commit()
            response.update(reply_skipped_fields(e))
            return jsonify(response), 202
        response["llm_node_id"] = llm_node.id
        response["task_id"] = task_id
    db.session.commit()
    return jsonify(response), 202
