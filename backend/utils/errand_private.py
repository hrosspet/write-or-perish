"""The private half of an errand (A.240; docs/ERRANDS.md): the two requests
that know the person, before the note goes out and after the result is back.

Each has the usual context of a reply in that session (the prompt with the
profile, recent writing and intentions, then the session's entries) and no
tools at all: it can't search, and it can't write into memory. It goes to the
person's own chat model, by the rules of a reply (utils/llm_nodes), on the
training key only when everything in it is licensed for that."""
import logging

from flask import current_app

from backend.extensions import db
from backend.models import APICostLog, Node
from backend.utils.api_keys import (
    PayloadLicence, chain_inputs, determine_api_key_type,
    get_api_keys_for_usage)

logger = logging.getLogger(__name__)

NOTE_REQUEST, MEANING_REQUEST = "errand_note", "errand_meaning"


class NoAnswer(Exception):
    """The request couldn't be made or gave nothing; ``code`` is one of
    utils/errands.FAILURES."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def ask(errand, user, last, request_type, may_go_on, web_input=False):
    """The model's text to *last*, asked under the entry where the errand
    was agreed. *may_go_on* is called right before the request and raises
    when it may not go out any more. *web_input*: *last* holds an errand's
    result."""
    from backend.utils.thread_size import thread_length_refusal
    node = db.session.get(Node, errand.node_id)
    errand_id, user_id, model_id = errand.id, user.id, errand.model_id
    if thread_length_refusal(node, user_id, model_id, user=user) is not None:
        raise NoAnswer("too_long")
    for _ in range(3):
        messages, licence, used = _context(node, user)
        may_go_on()
        if not _changed(used):
            break
    else:
        raise NoAnswer("changed")
    if web_input:
        from backend.utils.privacy import WEB_INPUT
        licence.to_chat("the result of an errand", WEB_INPUT)
    messages.append({"role": "user", "content": [
        {"type": "text", "text": last}]})
    keys = get_api_keys_for_usage(current_app.config, licence.key_type)
    # No transaction stays open while the model writes.
    db.session.commit()
    answer = _request(model_id, messages, keys, user_id)
    from backend.utils.cost import llm_cost_log_fields
    db.session.add(APICostLog(
        user_id=user_id, model_id=model_id, request_type=request_type,
        request_ref=f"errand:{errand_id}",
        **llm_cost_log_fields(model_id, answer)))
    db.session.commit()
    return answer.get("content") or ""


def _request(model_id, messages, keys, user_id):
    from backend import llm_providers as lp
    from backend.utils import soft_limit
    from backend.utils.error_privacy import describe_exception
    from backend.utils.refusal_backoff import report_policy_block
    provider = current_app.config["SUPPORTED_MODELS"][model_id]["provider"]
    try:
        return lp.LLMProvider.get_completion(
            model_id, messages, keys, user_id=user_id)
    except Exception as e:  # noqa: BLE001 - the page says what happened
        soft_limit.reraise(e)
        code = lp.policy_block_code(e)
        if code:
            report_policy_block(user_id, code, model_id, "errand")
            raise NoAnswer("declined") from None
        lp.note_account_failure(e, provider, model=model_id)
        logger.warning("errand: a private request to %s failed: %s",
                       model_id, describe_exception(e))
        raise NoAnswer("provider") from None


def _context(node, user):
    """(messages, licence, {node id: updated_at} of what is in them)."""
    from backend.tasks import llm_completion as lc
    from backend.utils import quotes
    from backend.utils.privacy import shown_as_deleted
    from backend.utils.timefmt import local_stamp
    # Not a reply that is still being written (a spoken yes).
    chain = [n for n in lc._load_node_chain(node, user.id)
             if n.llm_task_status not in ("pending", "processing")]
    alive = [n for n in chain if not shown_as_deleted(n, user.id)]
    licence = PayloadLicence(determine_api_key_type(chain, logger=logger),
                             logger=logger, label=f"Errand under {node.id}",
                             track_rows=True)
    licence.mark(*chain_inputs(chain))
    prompt = next((n for n in alive if n.has_artifact("prompt")), None)
    zone = user.timezone or "UTC"
    messages = []
    for n in chain:
        stamp = local_stamp(n.updated_at or n.created_at, zone)
        is_model = n.node_type == "llm" or n.llm_model is not None
        if n is prompt:
            text, unlicensed, inputs = lc.system_render(n, user.id)
            licence.mark(*inputs)
            if unlicensed:
                licence.to_chat(unlicensed)
        elif n not in alive:
            text = (f"{stamp} [Earlier message in this thread was deleted by "
                    "the author]")
        elif is_model:
            text = f"{stamp} {n.get_content()}"
        else:
            author = n.user.username if n.user else "Unknown"
            # Only the session's own prompt brings profile and writing in.
            text = lc.blank_personal_placeholders(
                f"{stamp} author {author}: {n.get_content()}")
            mine = lc.node_is_users(n, user.id)
            if quotes.has_quotes(text):
                text, ids = quotes.resolve_quotes(
                    text, user.id, for_llm=True, tz_name=zone,
                    only=None if mine else lc._quotable_for_thread(n),
                    inside=quotes.quotes_inside(
                        user.id, lc._quotable_for_thread),
                    keep_ext=quotes.reference_markers_kept(user.id))
                licence.note_nodes(ids)
            if mine and quotes.has_ext_quotes(text):
                text, ids = quotes.resolve_ext_quotes(
                    text, user.id, for_llm=True)
                licence.note_external(ids)
            text = quotes.release_quotes(text)
        messages.append({"role": "assistant" if is_model else "user",
                         "content": [{"type": "text", "text": text}]})
    # As they were read, not as they are by now.
    read = alive + [db.session.get(Node, i)
                    for i in licence.rows.get("node", ())]
    return messages, licence, {
        n.id: (n.updated_at, n.deleted_at, n.ai_usage) for n in read if n}


def _changed(used):
    """Whether an entry in the prompt was edited, deleted or closed to AI
    since it was read for it."""
    rows = db.session.query(
        Node.id, Node.updated_at, Node.deleted_at, Node.ai_usage).filter(
        Node.id.in_(set(used))).all()
    return {row[0]: tuple(row[1:]) for row in rows} != used
