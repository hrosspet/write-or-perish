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
the provider's own blocks as they came; and, for Anthropic, ``{"by": "us",
"results": [{"id": ..., "text": ...}]}`` after a request that ended with
calls for Loore to answer (``read_pdf``, utils/errand_pdf). OpenAI's request
has no such tool: a call would end it, and what it had read by then can't be
sent along to a second one."""
import json
import logging
import time
from dataclasses import dataclass, field

from flask import current_app

from backend.utils import errand_pdf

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
    ours: bool = False      # Loore is asked to read a PDF


@dataclass
class Answer:
    """What one request gave.

    ended: "done"; "paused" (the provider wants to be asked to go on);
    "called" (``calls`` have to be answered before it goes on);
    "cut" (at the output limit); "refused"; and for a stream that did not
    reach its end "broken" (it may be sent again), "stopped", "late" or
    "limit" (*on_step* said that this step is one too many), with what came
    until then. "declined" (the provider's content filter), "account" (a
    key or its credit) and "error" (any other error the provider names) are
    not sent again.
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
    # As llm_cost_log_fields reads it. ``counted``: these are the provider's
    # numbers at the end; until then only what it named at the beginning.
    usage: dict = field(default_factory=dict)
    counted: bool = False
    # For the cost of a request without numbers (``expected_fields``): the
    # tokens that were sent, and the steps taken so far by kind.
    sent: int = 0
    called: dict = field(
        default_factory=lambda: {"search": 0, "page": 0})
    # For the caller: its steps as the page shows them.
    trail: list = field(default_factory=list)
    # The PDFs Loore has to read for it: [{"id", "url", "part"}].
    calls: list = field(default_factory=list)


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
    Step, with the Answer as far as it has come, and ends the stream by
    returning True. *deadline*: a
    time.monotonic() value. *no_tools*: the model may only write."""
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    provider, max_tokens = cfg["provider"], _max_tokens(cfg)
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


def _max_tokens(cfg):
    from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS
    return min(cfg.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
               DEFAULT_MAX_OUTPUT_TOKENS)


def _collected(call, name, cfg, kwargs, api_key, watch, user_id):
    from backend import llm_providers as lp
    from backend.utils import soft_limit
    from backend.utils.refusal_backoff import report_policy_block
    from backend.utils.error_privacy import describe_exception
    so_far = Answer(ended="broken", sent=tokens_of(
        [kwargs.get("system") or kwargs.get("instructions"),
         kwargs.get("messages") or kwargs.get("input")]))
    watch.answer = so_far
    try:
        return call(kwargs, api_key, watch, so_far)
    except _Stop as stop:
        so_far.ended = stop.why
    except Exception as e:  # noqa: BLE001 - told apart below
        soft_limit.reraise(e)
        code = lp.policy_block_code(e)
        if lp.note_account_failure(e, name, model=cfg["api_model"],
                                   api_key=api_key) is not None:
            so_far.ended = "account"
        elif code:
            report_policy_block(user_id, code, cfg["api_model"], "errand")
            so_far.ended = "declined"
        elif (lp._transient_request_error(e)
                or lp._retryable_stream_error(e)
                or isinstance(e, _NoEnd)):
            logger.warning("%s: an errand's stream broke off (%s)", name,
                           type(e).__name__)
            so_far.ended = "broken"
        elif isinstance(e, _providers_errors()):
            logger.error("%s ended an errand's request: %s", name,
                         describe_exception(e))
            so_far.ended = "error"
        else:
            raise
    return so_far


def _providers_errors():
    import anthropic
    import httpx
    import openai
    from backend.llm_providers import OpenAIStreamError
    return (anthropic.AnthropicError, openai.OpenAIError, OpenAIStreamError,
            httpx.HTTPError)


class _Stop(Exception):
    def __init__(self, why):
        super().__init__(why)
        self.why = why


class _NoEnd(Exception):
    """The stream ended without its last event."""


class _Watch:
    """Asked at every event of a stream."""

    def __init__(self, on_step, should_stop, deadline):
        self._on_step = on_step or (lambda step, answer: None)
        self.answer = None
        self.should_stop = should_stop or (lambda: False)
        self.deadline = deadline
        self.asked_at = time.monotonic()

    def step(self, step):
        self.answer.called[step.kind] += 1
        if self._on_step(step, self.answer):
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
        if turn.get("results"):
            # Nothing else may stand beside them: a search that was asked
            # for in the same breath runs only then.
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": result["id"],
                 "content": [{"type": "text", "text": result["text"]}]}
                for result in turn["results"]]})
        elif turn["by"] == "us":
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
             "max_content_tokens": page_tokens},
            errand_pdf.TOOL],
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
            # Written down before anything can end it: from here it is paid.
            if event.type == "message_start":
                so_far.started = True
                so_far.usage["input_tokens"] = (
                    event.message.usage.input_tokens or 0)
                for name in ("cache_read_input_tokens",
                             "cache_creation_input_tokens"):
                    so_far.usage[name] = getattr(
                        event.message.usage, name, 0) or 0
            watch.look()
            if event.type != "content_block_stop":
                continue
            block = _plain(event.content_block)
            so_far.blocks.append(block)
            if block["type"] == "text":
                line = _last_line(block.get("text")) or line
            elif block["type"] in ("server_tool_use", "tool_use"):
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
    so_far.counted = True
    used = getattr(usage, "server_tool_use", None)
    billed = getattr(used, "web_search_requests", None)
    if billed is not None:
        so_far.searches = billed
    so_far.calls = [_call(b) for b in so_far.blocks if b["type"] == "tool_use"]
    so_far.ended = {
        "pause_turn": "paused", "refusal": "refused", "max_tokens": "cut",
        "tool_use": "called",
        "model_context_window_exceeded": "cut"}.get(message.stop_reason,
                                                    "done")
    return so_far


def _anthropic_step(block, line):
    given = block.get("input") or {}
    if block.get("name") in ("web_fetch", errand_pdf.TOOL["name"]):
        return Step("page", line, url=str(given.get("url") or ""),
                    ours=block["name"] == errand_pdf.TOOL["name"])
    return Step("search", line, words=str(given.get("query") or ""))


def _call(block):
    given = block.get("input") or {}
    part = given.get("part")
    return {"id": block["id"], "url": str(given.get("url") or "").strip(),
            "part": part if isinstance(part, int) and part > 0 else 1}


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


def without_loose_end(blocks, answered=()):
    """*blocks* so that something else can follow them: a tool call whose
    result never came is left out, and so is thinking at the very end. Both
    are refused when a new message comes after them. *answered*: the calls
    whose results stand in that message."""
    done = {b.get("tool_use_id") for b in blocks} | set(answered)
    kept = [b for b in blocks if b.get("id") in done
            or b.get("type") not in ("server_tool_use", "tool_use")]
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
    so_far.counted = True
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

# For a request whose numbers the provider hasn't named: it is paid for all
# the same. Careful guesses, so that it is rather too much than too little.
# A search or page brings this many tokens. Measured 2026-12-23: at Anthropic
# about 12,000 for a search and 4,000 for a page, and every later step reads
# all of it again, from the cache; at OpenAI 4,600 to 6,400, counted once:
# its own steps in between are not billed again.
CALL_TOKENS = {"anthropic": 12_000, "openai": 7_000}
# OpenAI's web search describes itself to the model at this length.
SEARCH_TOKENS = 4_000
CALL_OUTPUT_TOKENS = 200
RESULT_OUTPUT_TOKENS = 8_000
CHARS_PER_TOKEN = 3


def tokens_of(value):
    """About how many tokens *value* has."""
    text = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False)
    return len(text) // CHARS_PER_TOKEN


def cost_fields(model_id, answer):
    """The columns of the errand's cost row (APICostLog) by the provider's
    numbers: the tokens as for every other request, and the fee of its
    searches."""
    return _fields(model_id, answer.usage, answer.searches)


def expected_fields(model_id, answer, ahead, writes, brings=None):
    """The same for a request without numbers, by the steps it has taken
    and *ahead* more. *writes*: the result comes in it too. *brings*: how
    many tokens a step brings, where that is known better."""
    provider = current_app.config["SUPPORTED_MODELS"][model_id]["provider"]
    calls = sum(answer.called.values()) + ahead
    brings = brings or CALL_TOKENS[provider]
    begun = answer.usage
    sent = answer.sent + (0 if provider == "anthropic" else SEARCH_TOKENS)
    read = begun.get("cache_read_input_tokens") or 0
    new = ((begun.get("input_tokens") or 0)
           + (begun.get("cache_creation_input_tokens") or 0)) or sent
    again = sum(read + new + call * brings for call in range(calls))
    new += calls * brings
    said = tokens_of("".join(b.get("text") or "" for b in answer.blocks))
    output = (max(said, RESULT_OUTPUT_TOKENS if writes else 0)
              + calls * CALL_OUTPUT_TOKENS)
    usage = {"output_tokens": output, **(
        {"cache_read_input_tokens": read + again,
         "cache_creation_input_tokens": new}
        if provider == "anthropic" else
        {"input_tokens": new, "cache_write_subset_tokens": sent})}
    return _fields(model_id, usage, answer.called["search"] + ahead)


def dearest(model_id, sent, calls):
    """The most that one OpenAI request with *calls* searches and pages may
    cost, in microdollars: every one of them a search, long pages, and
    output up to the request's limit."""
    new = sent + SEARCH_TOKENS
    return _fields(model_id, {
        "input_tokens": new + calls * CALL_TOKENS["openai"],
        "cache_write_subset_tokens": new, "output_tokens": _max_tokens(
            current_app.config["SUPPORTED_MODELS"][model_id])},
        calls)["cost_microdollars"]


def new_tokens_cost(model_id, tokens):
    """What it costs to read *tokens* more for the first time."""
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    return tokens * cfg["input_price_per_mtok"] * 1.25


def unpaid(exc):
    """Whether a request that ended with *exc* was never answered: the
    provider turned it down, or was never reached. The provider's own error
    may stand behind one or two of llm_providers'."""
    import httpx
    while exc is not None:
        if ((getattr(exc, "status_code", None) or 0) >= 400
                or isinstance(exc, (httpx.ConnectError,
                                    httpx.ConnectTimeout))):
            return True
        exc = exc.__cause__
    return False


def _fields(model_id, usage, searches):
    from backend.utils.cost import llm_cost_log_fields
    fields = llm_cost_log_fields(model_id, usage)
    fields["cost_microdollars"] += searches * SEARCH_FEE_MICRODOLLARS
    return fields
