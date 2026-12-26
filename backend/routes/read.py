"""Community Archive reading (PoC, 2026-09-13), called Glean in the app
since #435: one request that reads a day of the archive against the user
and answers whether anything in it is worth their time (see
backend/utils/ca_feed.py for the reply shape, utils/glean.py for who
gleans).

Three entry points:

  POST /api/read/start            admin experiments: a fresh thread rooted
                                  on the 'read' prompt (profile +
                                  intentions + archive, no reflection),
                                  through the Batch API; honours
                                  auto_generate like /textmode/start
  POST /api/read/from-node/<id>   a glean, for every user who gleans (the
                                  rollout gate and their own switch), on
                                  the read model they pick or the default
                                  of their own provider: the
                                  'read_thread' prompt attached under an
                                  existing node, so the archive is read
                                  against the conversation above it; inside
                                  a thread that already has a read prompt
                                  it reads FURTHER instead: no second
                                  prompt, a read turn under <id> (marked
                                  "_read" in its tool_calls_meta) with the
                                  whole thread so far in view — the earlier
                                  picks, the user's marks and whatever was
                                  written since. Always a live call, and
                                  the reply is always created: the click
                                  is the request.
  POST /api/read/<id>/rerun       admin API, no button (#435 rework):
                                  cancel the reply's pending batch (if
                                  any) and run it again, through the
                                  batch or, with {"live": true}, the live
                                  API. Not while a live run of it is
                                  still going.

The prompt is never copied into a node. Like Voice / Text mode, the
prompt node's content stays empty and resolves through the linked
UserPrompt (attach_context_artifacts), which also pins the profile and
intentions snapshots the prompt's placeholders name. The LLM placeholder
under it carries the batch round-trip; the caller lands on that node,
which the thread page polls as "Processing…" until the batch returns.

Every node a read creates has AI usage 'chat' (FEED_AI_USAGE): the reply
quotes other people's public tweets, which Loore has no licence to train
on, so the user's 'train' default is lowered here and the node editor
refuses to raise it (routes/nodes.py). 'none' is refused: a read is an
AI call by definition.

That stamp is a record, not the guard. determine_api_key_type reads user
nodes only, so the placeholder's usage never reaches key selection and
the prompt node's is only one vote among the chain's. What actually
keeps the tweets off the training key is llm_completion forcing
key_type='chat' on every turn of a read thread — the render on a read,
the earlier picks' resolved quotes on a chat turn.
"""
import json
import uuid
from datetime import datetime

from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from backend.utils.error_privacy import describe_exception
from backend.models import Node
from backend.extensions import db
from backend.utils.prompts import get_user_prompt_record
from backend.utils.llm_nodes import (
    REPLY_NOT_QUEUED_MESSAGE, AIUsageRefused, ai_usage_refused_response,
    create_llm_placeholder, current_read_model, enqueue_reply_job,
    is_read_model, reply_refusal, resolve_read_model,
)
from backend.utils.placeholders import (
    UserExportValidationError, ca_tweets_allowed, ca_tweets_denied_message,
)
from backend.utils.context_artifacts import attach_context_artifacts
from backend.utils.ca_feed import (
    FEED_AI_USAGE, READ_PROMPT_KEYS, READ_FURTHER_MARKER,
)

read_bp = Blueprint("read", __name__)

ROOT_PROMPT_KEY = 'read'
THREAD_PROMPT_KEY = 'read_thread'
# A glean's prompt node and reply are created private, whatever the
# thread's privacy (#435): the prompt pins its owner's profile and
# intentions. The owner can change the reply's privacy afterwards.
READ_PRIVACY = 'private'


def _resolve_model(anchor_node):
    """A read runs only on a read model (#355). The model the request
    names, when the user may choose one (an admin, or anyone who gleans)
    and it is one of their choices (glean.glean_choices; Peter,
    2026-12-21: an admin every read model, everyone else Luna or Haiku,
    an account kept to one provider too); any other is refused with 400,
    nothing created. With no model named, the
    default (resolve_read_model): for an account kept to one provider
    that provider's glean model (Haiku 5.5, GPT-5.6 Luna), else the
    user's earlier read in the thread, else the glean model set for the
    provider of the user's chat model (GLEAN_MODEL_*; GPT-5.6 Luna for
    both, Peter, 2026-10-14). Never the chat default: a conversation on
    Opus does not carry into a read. A model named by a user who may not
    choose is ignored.

    ``model_picked`` (true): the person picked *model* in the picker; the
    apps send a model only then. For an account that keeps to one
    provider, a model of the other provider sent without it (an app
    installed before the flag sends its preselected default) is not a
    pick, and the account's default runs (glean.crosses_without_pick):
    Loore never sends such an account's writing to the other provider on
    its own."""
    from backend.utils.glean import (
        GleanModelUnavailable, crosses_without_pick, glean_model_refusal,
        may_choose_glean_model,
    )
    data = request.get_json(silent=True) or {}
    # The request's user (Flask-Login loads it per request).
    model_id = data.get("model") if may_choose_glean_model(
        current_user) else None
    if model_id and crosses_without_pick(
            current_user, current_read_model(model_id) or model_id,
            data.get("model_picked") is True):
        current_app.logger.info(
            "Glean for user %s: %s sent without a pick; the account keeps "
            "to one provider, its default runs", current_user.id, model_id)
        model_id = None
    if not model_id:
        try:
            return resolve_read_model(anchor_node, user=current_user)[0], None
        except GleanModelUnavailable as e:
            return None, (jsonify({"error": str(e)}), 400)
    # A retired read model (a picker opened before it was retired) runs
    # as the one named to replace it (GPT-6 Sol → GPT-6.2 Sol).
    model_id = current_read_model(model_id) or model_id
    if (not is_read_model(model_id)
            and getattr(current_user, "is_admin", False) is True):
        names = [cfg.get("display_name", key)
                 for key, cfg in current_app.config["SUPPORTED_MODELS"].items()
                 if is_read_model(key)]
        return None, (jsonify({
            "error": f"Reads run on {', '.join(names)}; not on {model_id}.",
        }), 400)
    refused = glean_model_refusal(current_user, model_id)
    if refused:
        return None, (jsonify({"error": refused}), 400)
    return model_id, None


def _attach_prompt_node(prompt_key, parent_id):
    """The read prompt node, always private whatever the thread's privacy
    (#435): it pins its owner's profile and intentions, which are for
    their own reads only."""
    prompt_record = get_user_prompt_record(current_user.id, prompt_key)
    prompt_node = Node(
        user_id=current_user.id,
        human_owner_id=current_user.id,
        parent_id=parent_id,
        node_type="user",
        privacy_level=READ_PRIVACY,
        ai_usage=FEED_AI_USAGE,
    )
    db.session.add(prompt_node)
    db.session.flush()
    attach_context_artifacts(
        prompt_node.id, current_user.id, prompt_record=prompt_record,
    )
    return prompt_node


def _start(prompt_key, parent, model_id, auto_generate=True, read_live=True):
    """Create the prompt node and its LLM placeholder, both private;
    commit; respond.
    A refused placeholder (the pre-flight in create_llm_placeholder) rolls
    the prompt node back too: there is nothing to keep without the reply.
    With auto_generate off only the prompt node is created (the user
    picks a model and asks for the reply on the thread page), as
    /textmode/start does. *read_live* False marks the read for the Batch
    API (the admin's /read/start); a glean is always live."""
    from backend.utils.glean import GleanModelUnavailable
    prompt_node = _attach_prompt_node(
        prompt_key, parent.id if parent else None)
    if not auto_generate:
        db.session.commit()
        return jsonify({"prompt_node_id": prompt_node.id}), 202
    try:
        llm_node, task_id = create_llm_placeholder(
            prompt_node.id, model_id, current_user.id,
            ai_usage=FEED_AI_USAGE, read_live=read_live,
            read_model_checked=True,
        )
    except (UserExportValidationError, GleanModelUnavailable) as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    except AIUsageRefused as e:
        db.session.rollback()
        return ai_usage_refused_response(e)
    db.session.commit()
    return jsonify({
        "prompt_node_id": prompt_node.id,
        "llm_node_id": llm_node.id,
        "task_id": task_id,
    }), 202


# The account is being deleted (#269): no Read starts, like the other
# jobs that read the user's writing. A waiting "Delete all my content"
# does not stop Glean (#590): it reads only what was written since. Users
# know the read as Glean (#435); the web and the iPhone app show this
# text as it comes.
READ_ON_HOLD_MESSAGE = "Glean is off while your account is being deleted."


def _on_hold_response():
    from backend.utils.hidden_rows import account_on_hold
    if account_on_hold(current_user.id):
        return jsonify({"error": READ_ON_HOLD_MESSAGE,
                        "code": "writing_on_hold"}), 409
    return None


@read_bp.route("/start", methods=["POST"])
@login_required
def start_read():
    """A fresh thread: the 'read' prompt as root, the reply under it.
    Admin experiments only (#435): a glean always answers a reflection."""
    held = _on_hold_response()
    if held is not None:
        return held
    if not getattr(current_user, "is_admin", False):
        return jsonify({"error": ca_tweets_denied_message()}), 403
    model_id, err = _resolve_model(None)
    if err:
        return err
    if current_user.default_ai_usage == 'none':
        return ai_usage_refused_response(AIUsageRefused(scope="account"))
    data = request.get_json(silent=True) or {}
    auto_generate = bool(data.get("auto_generate", True))
    return _start(ROOT_PROMPT_KEY, None, model_id,
                  auto_generate=auto_generate, read_live=False)


@read_bp.route("/from-node/<int:node_id>", methods=["POST"])
@login_required
def start_read_from_node(node_id):
    """A glean (#435): the 'read_thread' prompt under *node_id*, the reply
    under that, so the archive is read against the whole conversation
    above. For users who glean (the rollout gate and their own switch).
    The click is the request: the reply is always created, as a live
    call (create_llm_placeholder marks it). No glean while the account
    is being deleted: 409 writing_on_hold (#269; a waiting "Delete all my
    content" does not stop it, #590)."""
    from backend.utils.glean import glean_enabled
    held = _on_hold_response()
    if held is not None:
        return held
    if not ca_tweets_allowed(current_user):
        return jsonify({"error": ca_tweets_denied_message()}), 403
    if not glean_enabled(current_user):
        return jsonify({
            "error": "Glean is off for your account. You can turn it on "
                     "in Account settings.",
        }), 403
    # People's tick on the Account page, where the account has a choice of
    # sources (utils/glean_sources), as the News and World risks routes
    # check theirs. With News open to everyone, Glean is on by default for
    # an account without X data and People is unticked there: an app that
    # predates the sources would glean tweets with its plain Glean button.
    # An admin's experiments keep the route.
    from backend.utils import glean_sources
    if (getattr(current_user, "is_admin", False) is not True
            and glean_sources.PEOPLE not in glean_sources.enabled(
                current_user)):
        return jsonify({
            "error": "People is not among your Glean sources. You can "
                     "tick it in Account settings.",
        }), 403
    node = Node.query.get(node_id)
    if node is None or node.deleted_at is not None:
        return jsonify({"error": "Node not found"}), 404
    if node.human_owner_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    # A failed reply is never read: a glean asked for under one (the Glean
    # button or the menu entry on a failed gleaning) starts from its parent,
    # so the failed placeholder text never reaches the model (#435 review).
    parent = node.parent
    if ((node.node_type == "llm" or node.llm_model)
            and node.llm_task_status == "failed" and parent is not None
            and parent.deleted_at is None
            and parent.human_owner_id == current_user.id):
        node = parent
    # The read sends the whole thread above the node: refused before the
    # prompt is attached when any of it keeps AI out.
    refused = reply_refusal(node, current_user.id)
    if refused is not None:
        return ai_usage_refused_response(refused)
    model_id, err = _resolve_model(node)
    if err:
        return err
    # Glean again only where the thread has a read prompt of the user's
    # own; else a new one of theirs under this node (#435).
    from backend.utils.glean import own_read_prompt_above
    if own_read_prompt_above(node, current_user, include_poc=getattr(
            current_user, "is_admin", False) is True):
        return _glean_again(node, model_id)
    return _start(THREAD_PROMPT_KEY, node, model_id)


def _glean_again(node, model_id):
    """Read further: the thread already has the user's read prompt — a
    read turn under *node*, the day rendered again against everything
    above, created private. The marker is what tells the task this is a
    read and not a chat about the picks (_ca_turn); it is written in the
    commit that creates the node."""
    from backend.utils.glean import GleanModelUnavailable
    try:
        llm_node, task_id = create_llm_placeholder(
            node.id, model_id, current_user.id,
            ai_usage=FEED_AI_USAGE,
            meta=[{"name": READ_FURTHER_MARKER}],
            read_model_checked=True,
        )
    except (UserExportValidationError, GleanModelUnavailable) as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    except AIUsageRefused as e:
        db.session.rollback()
        return ai_usage_refused_response(e)
    db.session.commit()
    return jsonify({"llm_node_id": llm_node.id, "task_id": task_id}), 202


@read_bp.route("/sources", methods=["GET"])
@login_required
def glean_sources_route():
    """The Glean menu's rows (NEWS_GLEAN_V1): each source the user has
    enabled, by name, with what a glean of it would read ("635 articles,
    last day"). Without the experiment the one row is People."""
    from backend.utils import glean_sources
    rows = []
    for key in glean_sources.enabled(current_user):
        try:
            line = glean_sources.waiting(key, user=current_user)
        except Exception:  # noqa: BLE001 - a count is optional
            current_app.logger.warning("glean sources: no count for %s", key)
            line = ""
        rows.append({"key": key, "name": glean_sources.NAMES[key],
                     "waiting": line})
    return jsonify({"sources": rows,
                    "selected": glean_sources.selected(current_user)}), 200


@read_bp.route("/news/from-node/<int:node_id>", methods=["POST"])
@login_required
def start_news_from_node(node_id):
    """Glean news (NEWS_GLEAN_V1, experimental; utils/news_glean.py): the
    'read_news' prompt under *node_id* and the reply under it, so the last
    day of news articles is read against the conversation above, the
    profile and the intentions. Inside a thread that already has the
    user's news prompt it gleans again instead: a read turn under the node
    (NEWS_FURTHER_MARKER), no second prompt. Live, on the model a Glean
    would use (the request's, for a user who may choose one; else the
    glean model set for the user's provider). 404 while the switch is
    off; admins only unless NEWS_GLEAN_FOR_ALL is on, then every account
    inside Glean's rollout gate (news_glean.source_granted)."""
    return _news_like_from_node(node_id, "news")


@read_bp.route("/world-risks/from-node/<int:node_id>", methods=["POST"])
@login_required
def start_world_risks_from_node(node_id):
    """Glean World risks (NEWS_GLEAN_V1, experimental; utils/world_risks):
    the 'read_world_risks' prompt under *node_id* and the reply under it,
    so the Sentinel monitor's newest digest is read against the
    conversation above, the profile and the intentions; inside a thread
    that has the user's World risks prompt, a read turn under the node
    (WORLD_RISKS_FURTHER_MARKER). As Glean news, with its own switch
    (WORLD_RISKS_FOR_ALL), and only while a Sentinel sign-in is stored."""
    return _news_like_from_node(node_id, "world_risks")


def _news_like_from_node(node_id, source):
    """The news and World risks gleans' start (see the two routes)."""
    from backend.utils import news_glean, world_risks
    if not news_glean.news_glean_on():
        return jsonify({"error": "Not found"}), 404
    held = _on_hold_response()
    if held is not None:
        return held
    if source == "world_risks":
        key = world_risks.PROMPT_KEY
        if not world_risks.available(current_user):
            return jsonify({"error": world_risks.DENIED_MESSAGE}), 403
    else:
        key = news_glean.NEWS_PROMPT_KEY
        if not news_glean.news_glean_available(current_user):
            return jsonify({"error": news_glean.NEWS_DENIED_MESSAGE}), 403
    # Glean's own switch, as the People route checks it, and the source's
    # tick on the Account page (utils/glean_sources).
    from backend.utils import glean_sources
    from backend.utils.glean import glean_enabled
    if not glean_enabled(current_user):
        return jsonify({
            "error": "Glean is off for your account. You can turn it on "
                     "in Account settings.",
        }), 403
    if source not in glean_sources.enabled(current_user):
        return jsonify({
            "error": f"{glean_sources.NAMES[source]} is not among your "
                     "Glean sources. You can tick it in Account settings.",
        }), 403
    node = Node.query.get(node_id)
    if node is None or node.deleted_at is not None:
        return jsonify({"error": "Node not found"}), 404
    if node.human_owner_id != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    # A failed reply is never read: one asked for under a failed reply
    # starts from its parent, as Glean does.
    parent = node.parent
    if ((node.node_type == "llm" or node.llm_model)
            and node.llm_task_status == "failed" and parent is not None
            and parent.deleted_at is None
            and parent.human_owner_id == current_user.id):
        node = parent
    refused = reply_refusal(node, current_user.id)
    if refused is not None:
        return ai_usage_refused_response(refused)
    model_id, err = _resolve_model(node)
    if err:
        return err
    if news_glean.own_news_prompt_above(node, current_user, key=key):
        return _glean_news_again(node, model_id, source)
    return _start(key, node, model_id)


def _glean_news_again(node, model_id, source="news"):
    """Glean news (or World risks) again: a read turn under *node* in a
    thread that has the user's prompt of that source, marked so the task
    reads that source and lists what the thread's earlier gleans of it
    did not."""
    from backend.utils.glean import GleanModelUnavailable
    from backend.utils.news_glean import (
        NEWS_FURTHER_MARKER, WORLD_RISKS_FURTHER_MARKER)
    marker = (WORLD_RISKS_FURTHER_MARKER if source == "world_risks"
              else NEWS_FURTHER_MARKER)
    try:
        llm_node, task_id = create_llm_placeholder(
            node.id, model_id, current_user.id,
            ai_usage=FEED_AI_USAGE,
            meta=[{"name": marker}],
            read_model_checked=True,
        )
    except (UserExportValidationError, GleanModelUnavailable) as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    except AIUsageRefused as e:
        db.session.rollback()
        return ai_usage_refused_response(e)
    db.session.commit()
    return jsonify({"llm_node_id": llm_node.id, "task_id": task_id}), 202


def _batch_entries(node):
    try:
        meta = json.loads(node.tool_calls_meta or "[]") or []
    except (json.JSONDecodeError, TypeError):
        meta = []
    return meta, [m for m in meta if isinstance(m, dict)
                  and m.get("name") == "_batch"]


def _cancel_submitted_batch(entry):
    """Ask the provider to cancel the batch of a submitted entry. Best
    effort: an error (already ended, gone, network) is reported on the
    entry and the rerun proceeds regardless, since the old task is
    revoked and its poll would find no submitted entry anyway."""
    from backend.utils import llm_batch
    from backend.utils.api_keys import get_api_keys_for_usage
    provider = entry.get("provider") or "anthropic"
    # The key the batch was submitted under (reads are chat-only; the
    # fallback covers entries from before the key type was stored).
    keys = llm_batch.apply_batch_key_override(
        get_api_keys_for_usage(current_app.config,
                               entry.get("key_type") or "chat"),
        current_app.config)
    cancel = {
        "anthropic": llm_batch.anthropic_batch_cancel_one,
        "openai": llm_batch.openai_batch_cancel_one,
    }.get(provider)
    if cancel is None:
        entry["cancel_error"] = f"unknown provider {provider}"
        return
    try:
        # The rerun never reads this batch again: its files go (#667).
        cancel(keys[provider], entry["batch_id"], delete_files=True)
    except Exception as e:  # noqa: BLE001 - reported, not fatal
        current_app.logger.warning(
            "Batch %s cancel failed: %s", entry.get("batch_id"),
            describe_exception(e))
        entry["cancel_error"] = type(e).__name__


@read_bp.route("/<int:node_id>/rerun", methods=["POST"])
@login_required
def rerun_read(node_id):
    """Cancel the reply's pending batch, if one is submitted, and run the
    reply again on the same node: through the batch again, or with
    {"live": true} through the live API (minutes instead of up to a day;
    the admin's testing loop). Works on a reply that has failed or waits
    on a batch; a completed reply is left alone (it has picks), and so
    is one whose live run is still going: a second run would render into
    the same reply while the first one runs (#435). Admin-only, and only
    through the API: a user retries a glean with Glean again. A batch
    rerun marks the reply for the batch (READ_BATCH_MARKER); a live one
    removes that mark."""
    from backend.utils.glean import READ_BATCH_MARKER, READ_LIVE_MARKER
    if not getattr(current_user, "is_admin", False):
        return jsonify({"error": "Only an admin can rerun a glean."}), 403
    held = _on_hold_response()
    if held is not None:
        return held
    node = Node.query.get(node_id)
    if node is None or node.deleted_at is not None:
        return jsonify({"error": "Node not found"}), 404
    if (node.human_owner_id or node.user_id) != current_user.id:
        return jsonify({"error": "Unauthorized"}), 403
    parent = Node.query.get(node.parent_id) if node.parent_id else None
    is_llm = node.node_type == "llm" or node.llm_model is not None
    meta, batches = _batch_entries(node)
    marked = any(isinstance(m, dict) and m.get("name") in (
        READ_FURTHER_MARKER, READ_LIVE_MARKER, READ_BATCH_MARKER)
        for m in meta)
    is_read_reply = bool(batches) or marked or (
        parent is not None and parent.get_prompt_key() in READ_PROMPT_KEYS)
    if not is_llm or parent is None or not is_read_reply:
        return jsonify({"error": "Not a read reply."}), 400
    if node.llm_task_status not in ("pending", "processing", "failed"):
        return jsonify({
            "error": "This reply is finished; start a new read instead.",
        }), 409
    waits_on_batch = any(e.get("status") in ("submitted", "cancelling")
                         for e in batches)
    if node.llm_task_status != "failed" and not waits_on_batch:
        return jsonify({"error": "This glean is still running."}), 409
    if not node.llm_model:
        return jsonify({"error": "The reply has no model."}), 400
    # A run sends the thread again: not once it keeps AI out.
    refused = reply_refusal(parent, node.human_owner_id or node.user_id,
                            node.ai_usage)
    if refused is not None:
        return ai_usage_refused_response(refused)

    data = request.get_json(silent=True) or {}
    live = bool(data.get("live", False))
    drop = READ_BATCH_MARKER if live else READ_LIVE_MARKER
    meta = [m for m in meta if not (
        isinstance(m, dict) and m.get("name") == drop)]
    if not live and not any(isinstance(m, dict)
                            and m.get("name") == READ_BATCH_MARKER
                            for m in meta):
        meta.append({"name": READ_BATCH_MARKER})
    now = datetime.utcnow().isoformat(timespec="seconds")
    cancelled = []
    for entry in batches:
        if entry.get("status") not in ("submitted", "cancelling"):
            continue
        _cancel_submitted_batch(entry)
        entry["status"] = "cancelled"
        entry["cancelled_at"] = now
        cancelled.append(entry.get("batch_id"))

    # The old poll (a Celery retry chain under the old task id) is
    # revoked; the task also bails on its own when the node's task id
    # is no longer its own, in case the revoke never reaches a worker.
    from backend.tasks.llm_completion import generate_llm_response
    if node.llm_task_id:
        try:
            generate_llm_response.app.control.revoke(node.llm_task_id)
        except Exception as e:  # noqa: BLE001 - best effort
            current_app.logger.warning(
                "Revoke of task %s failed: %s", node.llm_task_id,
                describe_exception(e))
    # The new task id is chosen here and committed BEFORE the dispatch:
    # the task bails when the node's task id is not its own (the guard
    # against a lost revoke), so the id must be on the node before the
    # worker can pick the task up.
    task_id = str(uuid.uuid4())
    node.tool_calls_meta = json.dumps(meta) if meta else None
    node.llm_task_id = task_id
    node.llm_task_status = "processing"
    node.llm_task_progress = 0
    node.llm_task_error = None
    db.session.commit()
    # A job that can't be queued fails the reply (#385) instead of leaving
    # it 'processing' with no job behind it.
    queued = enqueue_reply_job(
        node, lambda: generate_llm_response.apply_async(
            args=(parent.id, node.id, node.llm_model,
                  node.human_owner_id or node.user_id),
            kwargs={"source_mode": None, "ca_live": live},
            task_id=task_id,
        ), record_task_id=False)
    if queued is None:
        return jsonify({"error": REPLY_NOT_QUEUED_MESSAGE,
                        "llm_node_id": node.id,
                        "cancelled_batches": cancelled}), 503
    return jsonify({
        "llm_node_id": node.id,
        "task_id": task_id,
        "live": live,
        "cancelled_batches": cancelled,
    }), 202
