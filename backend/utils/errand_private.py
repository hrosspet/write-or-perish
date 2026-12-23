"""The private half of an errand (A.240; docs/ERRANDS.md): the two requests
that know the person, before the note goes out and after the result is back.

Each has the usual context of a reply in that session (the prompt with the
profile, recent writing and intentions, then the session's entries) and no
tool that it could call: it can't search, and it can't write into memory. A
reply's tools stand in it all the same, withdrawn at its end, because then it
begins like the reply's request, byte for byte, and is read from the
provider's cache. Whatever the model answers, nothing here runs a tool. It
goes to the person's own chat model, by the rules of a reply
(utils/llm_nodes), on the training key only when everything in it is licensed
for that."""
import logging

from flask import current_app

from backend.extensions import db
from backend.models import Node
from backend.utils import errands
from backend.utils import web_requests as wr
from backend.utils.api_keys import (
    PayloadLicence, chain_inputs, determine_api_key_type,
    get_api_keys_for_usage)
from backend.utils.privacy import WEB_INPUT

logger = logging.getLogger(__name__)

NOTE_REQUEST, MEANING_REQUEST = "errand_note", "errand_meaning"
# What *last* may hold beside the session: (its name, its mark for the
# reply). Neither is an entry, so no entry's setting licenses it for
# training: it goes out on the chat key.
ANSWERS = ("the person's answers", None)
WEB_RESULT = ("the result of an errand", WEB_INPUT)
# About how much a note or a few paragraphs of Loore's words have, with the
# model's thinking before them: for the cost row until the provider counts.
OUTPUT_TOKENS = 1500


class NoAnswer(Exception):
    """The request couldn't be made or gave nothing; ``code`` is one of
    utils/errands.FAILURES."""

    def __init__(self, code, paid=False):
        super().__init__(code)
        self.code, self.paid = code, paid


def ask(errand, user, last, request_type, may_go_on, beside=None):
    """The model's text to *last*, asked under the entry where the errand
    was agreed. *may_go_on* is called right before the request and raises
    when it may not go out any more. *beside*: what else *last* holds,
    ANSWERS or WEB_RESULT."""
    from backend.utils.thread_size import thread_length_refusal
    node = db.session.get(Node, errand.node_id)
    user_id, model_id = user.id, errand.model_id
    if thread_length_refusal(node, user_id, model_id, user=user) is not None:
        raise NoAnswer("too_long")
    for _ in range(3):
        messages, licence, used, like = _context(node, user)
        may_go_on()
        if not _changed(used):
            break
    else:
        raise NoAnswer("changed")
    if beside:
        licence.to_chat(*beside)
    messages.append({"role": "user", "content": [
        {"type": "text", "text": last}]})
    keys = get_api_keys_for_usage(current_app.config, licence.key_type)
    # Its cost is written down before it goes, as an estimate that stands
    # when the provider names no number. No transaction stays open while
    # the model writes.
    from backend.utils.cost import llm_cost_log_fields
    log = errands.cost_row(errand, request_type, llm_cost_log_fields(
        model_id, {"input_tokens": wr.tokens_of(messages),
                   "output_tokens": OUTPUT_TOKENS}))
    db.session.flush()
    log_id = log.id
    db.session.commit()
    try:
        answer = _request(model_id, messages, keys, user_id, like, may_go_on)
    except NoAnswer as e:
        if not e.paid:
            errands.settle(None, log_id, None)
            db.session.commit()
        raise
    errands.settle(None, log_id, llm_cost_log_fields(model_id, answer))
    db.session.commit()
    return answer.get("content") or ""


def _request(model_id, messages, keys, user_id, like, may_go_on):
    """*like*: how the reply's request in this session begins (its tools
    and its cache key). A provider that doesn't take the tools with the word
    that none may be called gets the same request without any."""
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    if like["tools"] and (cfg["provider"] == "openai"
                          or cfg.get("withdraws_tools")):
        try:
            return _send(model_id, messages, keys, user_id,
                         withdraw_tools=True, **like)
        except _NotTaken:
            may_go_on()
            db.session.commit()
    return _send(model_id, messages, keys, user_id)


class _NotTaken(Exception):
    """The provider turned the form of the request down."""


def _send(model_id, messages, keys, user_id, **options):
    from backend import llm_providers as lp
    from backend.utils import soft_limit
    from backend.utils.error_privacy import describe_exception
    from backend.utils.refusal_backoff import report_policy_block
    provider = current_app.config["SUPPORTED_MODELS"][model_id]["provider"]
    try:
        return lp.LLMProvider.get_completion(
            model_id, messages, keys, user_id=user_id, **options)
    except Exception as e:  # noqa: BLE001 - the page says what happened
        soft_limit.reraise(e)
        code = lp.policy_block_code(e)
        if (options and code is None and lp.account_failure_kind(e) is None
                and getattr(e, "status_code", None) == 400):
            logger.warning("errand: %s doesn't take withdrawn tools: %s",
                           model_id, describe_exception(e))
            raise _NotTaken() from None
        if code:
            report_policy_block(user_id, code, model_id, "errand")
            raise NoAnswer("declined", not wr.unpaid(e)) from None
        lp.note_account_failure(e, provider, model=model_id)
        logger.warning("errand: a private request to %s failed: %s",
                       model_id, describe_exception(e))
        raise NoAnswer("provider", not wr.unpaid(e)) from None


def _context(node, user):
    """(messages, licence, {node id: updated_at} of what is in them, the
    tools and the cache key of a reply here)."""
    from backend.tasks import llm_completion as lc
    from backend.utils import quotes
    from backend.utils.privacy import shown_as_deleted
    from backend.utils.timefmt import local_stamp
    # Not a reply that is still being written (a spoken yes).
    whole = lc._load_node_chain(node, user.id)
    chain = [n for n in whole
             if n.llm_task_status not in ("pending", "processing")]
    like = {"tools": (lc.gated_voice_tools(current_app.config)
                      if lc._is_agentic_prompt(whole) else None),
            "prompt_cache_key": f"loore-t{whole[0].id}"}
    alive = [n for n in chain if not shown_as_deleted(n, user.id)]
    licence = PayloadLicence(determine_api_key_type(chain, logger=logger),
                             logger=logger, label=f"Errand under {node.id}",
                             track_rows=True)
    licence.mark(*chain_inputs(chain))
    prompt = next((n for n in alive if n.has_artifact("prompt")), None)
    zone = user.timezone or "UTC"
    # Where the provider's cache is read and written: where the reply marks
    # its request (llm_completion, #187) and at the end of the session, for
    # the errand's next request.
    messages, marks = [], {}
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
        marks["prompt" if n is prompt else
              "model" if is_model else "person"] = len(messages)
        messages.append({"role": "assistant" if is_model else "user",
                         "content": [{"type": "text", "text": text}]})
    for at in {*marks.values(), len(messages) - 1}:
        messages[at]["content"][-1]["cache_control"] = {"type": "ephemeral"}
    # As they were read, not as they are by now.
    read = alive + [db.session.get(Node, i)
                    for i in licence.rows.get("node", ())]
    return messages, licence, {
        n.id: (n.updated_at, n.deleted_at, n.ai_usage)
        for n in read if n}, like


def _changed(used):
    """Whether an entry in the prompt was edited, deleted or closed to AI
    since it was read for it."""
    rows = db.session.query(
        Node.id, Node.updated_at, Node.deleted_at, Node.ai_usage).filter(
        Node.id.in_(set(used))).all()
    return {row[0]: tuple(row[1:]) for row in rows} != used
