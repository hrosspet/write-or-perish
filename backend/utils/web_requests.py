"""One request of a model that may search the web (errands, A.240;
docs/ERRANDS.md, "The one who goes").

``LLMProvider.get_completion`` is made for replies: it knows tools that Loore
runs itself, keeps only the text of an answer, and starts a broken stream
again from the beginning, which here would search everything a second time.
So an errand's requests go through this module. It

- sends the search tools each provider runs on its side,
- hands every step on while it happens (what is said before a search, the
  search words, the page opened),
- gives back everything the next request has to carry, unchanged,
- never sends a request again by itself: what arrived before a stream broke
  is returned, and the caller decides,
- stops in the middle of a stream when asked to.

What a request carries is exactly: the system prompt, the conversation the
caller gives, the tools, and, for OpenAI, the keyed hash of the account that
every OpenAI request carries (utils/safety_identifier).

The conversation is a list of turns, the same for both providers:
``{"by": "us", "text": ...}`` and ``{"by": "model", "blocks": [...]}`` with
the provider's own blocks as they came."""
import json
import logging
import time
from dataclasses import dataclass, field

from flask import current_app

logger = logging.getLogger(__name__)

# The basic versions of the tools, called by the model itself: no code runs
# in between, and Anthropic keeps nothing of them (its page on zero data
# retention, read 2026-12-23).
ANTHROPIC_SEARCH = "web_search_20250305"
ANTHROPIC_FETCH = "web_fetch_20250910"

# What one search costs beside its tokens, in microdollars: 10 USD for a
# thousand at both providers (their pricing pages, read 2026-12-23). Failed
# searches cost nothing; opening a page costs only its tokens.
SEARCH_FEE_MICRODOLLARS = 10_000

# How often a running stream asks whether it should stop: a press of "Stop"
# takes this long at most, once something arrives.
STOP_CHECK_SECONDS = 2.0


@dataclass
class Step:
    """What the one who goes does now. *kind* "search" (``words``) or "page"
    (``url``); *line*: the sentence it wrote before it."""
    kind: str
    line: str = ""
    words: str = ""
    url: str = ""


@dataclass
class Answer:
    """What one request gave.

    ended: "done"; "paused" (the provider wants to be asked to go on);
    "cut" (at the output limit); "refused"; and for a stream that did not
    reach its end "broken", "stopped", "late" or "limit" (*on_step* said
    that this step is one too many), with what came until then.
    """
    ended: str
    blocks: list = field(default_factory=list)
    text: str = ""
    searches: int = 0
    pages: int = 0
    # {url: title} of every page and search result seen.
    sources: dict = field(default_factory=dict)
    # A search or page the provider refused because the limit was reached.
    at_limit: bool = False
    # Whether the provider had begun to answer: without that, nothing is
    # paid.
    started: bool = False
    # As llm_cost_log_fields reads it. ``estimated``: the stream did not
    # reach the provider's own count.
    usage: dict = field(default_factory=dict)
    estimated: bool = False


class Declined(Exception):
    """The provider's content filter blocked the request."""


def can_search(model_id):
    """Whether *model_id* can be sent the provider's search tool."""
    cfg = current_app.config["SUPPORTED_MODELS"].get(model_id) or {}
    return (cfg.get("provider") in ("anthropic", "openai")
            and cfg.get("web_search", True))


def ask(model_id, system, turns, api_keys, *, user_id, searches, pages,
        page_tokens, on_step=None, should_stop=None, deadline=None,
        no_tools=False):
    """Send one request and collect its stream. *searches* and *pages*: how
    many the model may use (Anthropic counts them over a turn that was
    paused, so they stay the same when it goes on). *on_step* gets each
    Step and ends the stream by returning True. *deadline*: a
    time.monotonic() value. *no_tools*: the model may only write."""
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    provider = cfg["provider"]
    from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS
    max_tokens = min(cfg.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
                     DEFAULT_MAX_OUTPUT_TOKENS)
    watch = _Watch(on_step, should_stop, deadline)
    if provider == "anthropic":
        kwargs = anthropic_request(
            cfg["api_model"], system, turns, max_tokens, searches, pages,
            page_tokens, no_tools)
        return _collected(_anthropic, "Anthropic", cfg, kwargs,
                          api_keys["anthropic"], watch, user_id)
    kwargs = openai_request(cfg["api_model"], system, turns, max_tokens,
                            searches + pages, user_id, no_tools)
    return _collected(_openai, "OpenAI", cfg, kwargs, api_keys["openai"],
                      watch, user_id)


def _collected(call, name, cfg, kwargs, api_key, watch, user_id):
    from backend import llm_providers as lp
    from backend.utils import soft_limit
    from backend.utils.refusal_backoff import report_policy_block
    so_far = Answer(ended="broken")
    try:
        return call(kwargs, api_key, watch, so_far)
    except _Stop as stop:
        so_far.ended = stop.why
    except Exception as e:  # noqa: BLE001 - told apart below
        soft_limit.reraise(e)
        lp.raise_for_account_failure(e, name, cfg["api_model"],
                                     api_key=api_key)
        code = lp.policy_block_code(e)
        if code:
            report_policy_block(user_id, code, cfg["api_model"], "errand")
            raise Declined() from e
        if not (lp._transient_request_error(e)
                or lp._retryable_stream_error(e)
                or isinstance(e, _NoEnd)):
            raise
        logger.warning("%s: an errand's stream broke off (%s)", name,
                       type(e).__name__)
        so_far.ended = "broken"
    if so_far.started:
        _estimate(so_far, kwargs)
    return so_far


class _Stop(Exception):
    def __init__(self, why):
        super().__init__(why)
        self.why = why


class _NoEnd(Exception):
    """The stream ended without its last event."""


class _Watch:
    """Asked at every event of a stream."""

    def __init__(self, on_step, should_stop, deadline):
        self._on_step = on_step or (lambda step: None)
        self.should_stop = should_stop or (lambda: False)
        self.deadline = deadline
        self.asked_at = time.monotonic()

    def step(self, step):
        if self._on_step(step):
            raise _Stop("limit")

    def look(self):
        now = time.monotonic()
        if self.deadline is not None and now >= self.deadline:
            raise _Stop("late")
        if now - self.asked_at >= STOP_CHECK_SECONDS:
            self.asked_at = now
            if self.should_stop():
                raise _Stop("stopped")


def _last_line(text):
    """The last line of *text* that says something."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


# ── Anthropic ───────────────────────────────────────────────────────────

def anthropic_request(model, system, turns, max_tokens, searches, pages,
                      page_tokens, no_tools=False):
    messages = []
    for turn in turns:
        if turn["by"] == "us":
            messages.append({"role": "user", "content": [
                {"type": "text", "text": turn["text"]}]})
        else:
            messages.append({"role": "assistant", "content": turn["blocks"]})
    # What was read stays in the provider's cache for five minutes: every
    # request of an errand reads all the pages again. The first mark covers
    # the prompt and the note; with one mark there, Anthropic marks the
    # results of its own tools by itself.
    messages[0]["content"][-1]["cache_control"] = {"type": "ephemeral"}
    if len(messages) > 1 and turns[-1]["by"] == "us":
        messages[-1]["content"][-1]["cache_control"] = {"type": "ephemeral"}
    kwargs = {
        "model": model, "max_tokens": max_tokens,
        "system": [{"type": "text", "text": system}],
        "messages": messages,
        "tools": [
            {"type": ANTHROPIC_SEARCH, "name": "web_search",
             "max_uses": searches},
            {"type": ANTHROPIC_FETCH, "name": "web_fetch", "max_uses": pages,
             "max_content_tokens": page_tokens}],
    }
    if no_tools:
        # The tools stay named: the conversation holds their results.
        kwargs["tool_choice"] = {"type": "none"}
    return kwargs


def _plain(block):
    """A block as it has to be sent back."""
    data = block.to_dict(mode="json") if hasattr(block, "to_dict") else block
    data = {k: v for k, v in data.items() if k != "parsed_output"}
    if data.get("type") == "text" and not data.get("citations"):
        data.pop("citations", None)
    return data


def _anthropic(kwargs, api_key, watch, so_far):
    from anthropic import Anthropic
    line = ""
    client = Anthropic(api_key=api_key)
    with client.messages.stream(**kwargs) as stream:
        for event in stream:
            watch.look()
            if event.type == "message_start":
                so_far.started = True
                so_far.usage["input_tokens"] = (
                    event.message.usage.input_tokens or 0)
                for name in ("cache_read_input_tokens",
                             "cache_creation_input_tokens"):
                    so_far.usage[name] = getattr(
                        event.message.usage, name, 0) or 0
            if event.type != "content_block_stop":
                continue
            block = _plain(event.content_block)
            so_far.blocks.append(block)
            if block["type"] == "text":
                line = _last_line(block.get("text")) or line
            elif block["type"] == "server_tool_use":
                watch.step(_anthropic_step(block, line))
                line = ""
            else:
                _count_result(block, so_far)
        message = stream.get_final_message()
    so_far.blocks = [_plain(b) for b in message.content]
    so_far.text = _text_after_tools(so_far.blocks)
    usage = message.usage
    so_far.usage = {
        "input_tokens": usage.input_tokens or 0,
        "output_tokens": usage.output_tokens or 0,
        "cache_read_input_tokens": usage.cache_read_input_tokens or 0,
        "cache_creation_input_tokens": usage.cache_creation_input_tokens or 0,
    }
    used = getattr(usage, "server_tool_use", None)
    billed = getattr(used, "web_search_requests", None)
    if billed is not None:
        so_far.searches = billed
    so_far.ended = {
        "pause_turn": "paused", "refusal": "refused", "max_tokens": "cut",
        "model_context_window_exceeded": "cut"}.get(message.stop_reason,
                                                    "done")
    return so_far


def _anthropic_step(block, line):
    given = block.get("input") or {}
    if block.get("name") == "web_fetch":
        return Step("page", line, url=str(given.get("url") or ""))
    return Step("search", line, words=str(given.get("query") or ""))


def _count_result(block, answer):
    """Count a finished search or page, and note where it led."""
    content = block.get("content")
    if block["type"] == "web_search_tool_result":
        if isinstance(content, list):
            answer.searches += 1
            for hit in content:
                if hit.get("url"):
                    answer.sources[hit["url"]] = hit.get("title") or ""
        elif (content or {}).get("error_code") == "max_uses_exceeded":
            answer.at_limit = True
    elif block["type"] == "web_fetch_tool_result":
        content = content or {}
        if content.get("type") == "web_fetch_result":
            answer.pages += 1
            url = content.get("url")
            title = (content.get("content") or {}).get("title")
            if url:
                answer.sources[url] = title or answer.sources.get(url) or ""
        elif content.get("error_code") == "max_uses_exceeded":
            answer.at_limit = True


def _text_after_tools(blocks):
    """The text behind the last search or page: what the model says at the
    end, without the lines it wrote on the way."""
    start = 0
    for i, block in enumerate(blocks):
        if block.get("type") not in ("text", "thinking", "redacted_thinking"):
            start = i + 1
    return "".join(b.get("text") or "" for b in blocks[start:]
                   if b.get("type") == "text").strip()


def without_loose_end(blocks):
    """*blocks* so that something else can follow them: a tool call whose
    result never came is left out, and so is thinking at the very end. Both
    are refused when a new message comes after them."""
    done = {b.get("tool_use_id") for b in blocks}
    kept = [b for b in blocks if b.get("type") != "server_tool_use"
            or b.get("id") in done]
    while kept and kept[-1].get("type") in ("thinking", "redacted_thinking"):
        kept.pop()
    return kept


# ── OpenAI ──────────────────────────────────────────────────────────────

def openai_request(model, system, turns, max_tokens, tool_calls, user_id,
                   no_tools=False):
    from backend.utils.safety_identifier import openai_safety_identifier
    items = []
    for turn in turns:
        if turn["by"] == "us":
            items.append({"role": "user", "content": turn["text"]})
        else:
            # What it said, as text: with store=False neither its searches
            # nor its reasoning can be sent back.
            items.append({"role": "assistant", "content": _said(turn)})
    kwargs = {
        "model": model, "instructions": system, "input": items,
        "max_output_tokens": max_tokens, "store": False,
        "safety_identifier": openai_safety_identifier(user_id)}
    if not no_tools:
        kwargs.update(
            tools=[{"type": "web_search"}], max_tool_calls=tool_calls,
            include=["web_search_call.action.sources"])
    return kwargs


def _said(turn):
    return "".join(b.get("text") or "" for b in turn["blocks"]
                   if b.get("type") == "text")


def _openai(kwargs, api_key, watch, so_far):
    import openai
    import httpx
    from backend.llm_providers import (
        OpenAIStreamError, _keepalive_socket_options)
    line, final = "", None
    with openai.DefaultHttpxClient(transport=httpx.HTTPTransport(
            socket_options=_keepalive_socket_options())) as http_client:
        client = openai.OpenAI(api_key=api_key, http_client=http_client)
        with client.responses.create(**kwargs, stream=True) as stream:
            for event in stream:
                so_far.started = True
                watch.look()
                if event.type == "response.output_item.done":
                    item = event.item
                    if item.type == "message":
                        text = _message_text(item)
                        so_far.blocks.append({"type": "text", "text": text})
                        line = _last_line(text) or line
                    elif item.type == "web_search_call":
                        step = _openai_step(item, line, so_far)
                        if step is not None:
                            watch.step(step)
                            line = ""
                elif event.type in ("response.completed",
                                    "response.incomplete"):
                    final = event.response
                    break
                elif event.type == "response.failed":
                    error = getattr(event.response, "error", None)
                    raise OpenAIStreamError(
                        getattr(error, "message", "response failed"),
                        getattr(error, "code", None))
                elif event.type == "error":
                    raise OpenAIStreamError(event.message, event.code)
    if final is None:
        raise _NoEnd()
    refused, messages = False, []
    for item in final.output:
        if item.type != "message":
            continue
        refused = refused or any(
            getattr(b, "type", None) == "refusal" for b in item.content)
        messages.append(_message_text(item))
        for block in item.content:
            for note in getattr(block, "annotations", None) or []:
                url = getattr(note, "url", None)
                if url:
                    so_far.sources[_without_marker(url)] = (
                        getattr(note, "title", None) or "")
    so_far.blocks = [{"type": "text", "text": t} for t in messages if t]
    so_far.text = (messages[-1] if messages else "").strip()
    details = getattr(final.usage, "input_tokens_details", None)
    so_far.usage = {
        "input_tokens": final.usage.input_tokens,
        "output_tokens": final.usage.output_tokens,
        "cached_tokens": getattr(details, "cached_tokens", 0) or 0,
        "cache_write_subset_tokens": getattr(
            details, "cache_write_tokens", 0) or 0,
    }
    so_far.ended = ("refused" if refused
                    else "cut" if final.status == "incomplete" else "done")
    return so_far


def _message_text(item):
    return "".join(getattr(b, "text", None) or "" for b in item.content)


def _without_marker(url):
    """OpenAI adds its own name to the addresses it cites."""
    for mark in ("?utm_source=openai", "&utm_source=openai"):
        url = url.replace(mark, "")
    return url


def _openai_step(item, line, answer):
    """The step a finished ``web_search_call`` was, counted; None for one
    without an action, or for a look inside a page already open."""
    action = getattr(item, "action", None)
    kind = getattr(action, "type", None)
    if kind == "search":
        if getattr(item, "status", None) != "failed":
            answer.searches += 1
        for source in getattr(action, "sources", None) or []:
            if getattr(source, "url", None):
                answer.sources.setdefault(source.url, "")
        words = getattr(action, "query", None) or " · ".join(
            getattr(action, "queries", None) or [])
        return Step("search", line, words=words or "")
    if kind == "open_page" and getattr(action, "url", None):
        answer.pages += 1
        answer.sources.setdefault(action.url, "")
        return Step("page", line, url=action.url)
    return None


# ── The cost ────────────────────────────────────────────────────────────

# About how many characters one token has, for a stream that ended before
# the provider counted. The real count of a request that ended is never
# replaced by this.
CHARS_PER_TOKEN = 4


def _estimate(answer, kwargs):
    """Tokens of a request that was cut off: it is paid for all the same.
    What was sent, what the tools brought and what the model wrote until
    then; the provider names no number."""
    sent = answer.usage.get("input_tokens")
    if not sent:
        sent = len(json.dumps(
            [kwargs.get("system") or kwargs.get("instructions"),
             kwargs.get("messages") or kwargs.get("input")],
            ensure_ascii=False)) // CHARS_PER_TOKEN
    brought = written = 0
    for block in answer.blocks:
        size = len(json.dumps(block, ensure_ascii=False)) // CHARS_PER_TOKEN
        if str(block.get("type", "")).endswith("_tool_result"):
            brought += size
        else:
            written += size
    answer.usage = {**answer.usage, "input_tokens": sent + brought,
                    "output_tokens": written}
    answer.estimated = True


def cost_fields(model_id, answer):
    """The columns of the errand's cost row (APICostLog): the tokens as for
    every other request, and the fee of its searches."""
    from backend.utils.cost import llm_cost_log_fields
    fields = llm_cost_log_fields(model_id, answer.usage)
    fields["cost_microdollars"] += answer.searches * SEARCH_FEE_MICRODOLLARS
    return fields
