"""
LLM Provider Abstraction Layer

This module provides a unified interface for calling different LLM providers
(OpenAI and Anthropic) with automatic format conversion.
"""
import json
import logging
import re
import socket
import time

import anthropic
import httpx
import openai
from anthropic import Anthropic
from openai import OpenAI
from flask import current_app

from backend.utils import soft_limit
from backend.utils.llm_batch import BatchItemPolicyBlocked, is_policy_block
from backend.utils.one_shot_cache import (
    CACHE_BREAKPOINT_KEY, EXPLICIT_CACHE_OPTIONS, ONE_SHOT_CACHE_OPTIONS,
    takes_prompt_cache_options)
from backend.utils.refusal_backoff import report_policy_block
from backend.utils.safety_identifier import openai_safety_identifier

logger = logging.getLogger(__name__)

# Room for thinking AND the answer. Models that always think (Opus 5.5)
# spend output tokens on reasoning before the first visible token; at the
# old 10k cap a long-input turn (a pasted chapter) could spend all of it
# thinking and come back with no text and no tool call. max_tokens is only
# a ceiling — it costs nothing unless the model uses it.
DEFAULT_MAX_OUTPUT_TOKENS = 32000

# Stop reasons that mean the reply was cut off, not finished. Claude 4.5+
# models also stop at the context window (input + max_tokens may exceed
# it), which leaves a prompt sized near the window with little output room.
TRUNCATED_STOP_REASONS = frozenset({"max_tokens",
                                    "model_context_window_exceeded"})

# The tool channel in a conversation's messages (#604). The thread's
# earlier artifact writes are replayed as the model's call and the
# system's answer to it: the assistant message carries
# {"type": "tool_use", "id", "name", "input"} blocks after its text, and
# the user message after it carries {"type": "tool_result", "tool_use_id",
# "content", "is_error"?} blocks. Anthropic takes the blocks as they are;
# the Responses API takes them as function_call / function_call_output
# items (responses_input). The Batch API path (utils/llm_batch) carries
# none: only a Read goes through a batch, and a Read is never agentic.
TOOL_BLOCK_TYPES = frozenset({"tool_use", "tool_result"})



def block_text(block):
    """The text one content block carries, for logs and size estimates:
    a text block's text, a tool result's content, a tool call's input as
    JSON."""
    if not isinstance(block, dict):
        return str(block)
    btype = block.get("type")
    if btype == "tool_result":
        content = block.get("content")
        if isinstance(content, list):
            return "".join(block_text(b) for b in content)
        return content or ""
    if btype == "tool_use":
        return json.dumps(block.get("input") or {})
    return block.get("text", "")


def message_text(msg):
    """All the text of one message (see block_text)."""
    content = msg.get("content")
    if isinstance(content, list):
        return "".join(block_text(b) for b in content)
    return content or ""


def responses_input(messages):
    """Messages → Responses API input items. Text blocks become one
    message item per run (input_text for user/system, output_text for
    assistant); plain strings pass through as they are. A tool_use block
    becomes a function_call item and a tool_result block a
    function_call_output item, in the order they come."""
    items = []
    for msg in messages:
        role = msg["role"]
        content = msg["content"]
        if not isinstance(content, list):
            items.append({"role": role, "content": content})
            continue
        block_type = "output_text" if role == "assistant" else "input_text"
        texts = []

        def _flush():
            if texts:
                items.append({"role": role, "content": list(texts)})
                texts.clear()

        for block in content:
            btype = block.get("type") if isinstance(block, dict) else None
            if btype == "tool_use":
                _flush()
                items.append({
                    "type": "function_call",
                    "call_id": block["id"],
                    "name": block["name"],
                    "arguments": json.dumps(block.get("input") or {}),
                })
            elif btype == "tool_result":
                _flush()
                items.append({
                    "type": "function_call_output",
                    "call_id": block["tool_use_id"],
                    "output": block_text(block),
                })
            else:
                part = {
                    "type": block_type,
                    "text": (block["text"]
                             if isinstance(block, dict) and "text" in block
                             else str(block)),
                }
                # An explicit prompt-cache breakpoint (GPT-5.6 and later):
                # only the callers that ask for one (the news glean's
                # scoring calls) put it on a block, and only for a model
                # that takes it.
                if (isinstance(block, dict)
                        and block.get(CACHE_BREAKPOINT_KEY)):
                    part[CACHE_BREAKPOINT_KEY] = dict(
                        block[CACHE_BREAKPOINT_KEY])
                texts.append(part)
        _flush()
    return items


def _without_cache_breakpoints(messages):
    """*messages* with no CACHE_BREAKPOINT_KEY on any block (the same
    list when none has one): a request that does not ask for explicit
    cache mode never sends a breakpoint."""
    def marked(msg):
        content = msg.get("content")
        return isinstance(content, list) and any(
            isinstance(b, dict) and CACHE_BREAKPOINT_KEY in b
            for b in content)
    if not any(marked(m) for m in messages or []):
        return messages
    out = []
    for msg in messages:
        if marked(msg):
            msg = dict(msg, content=[
                {k: v for k, v in b.items() if k != CACHE_BREAKPOINT_KEY}
                if isinstance(b, dict) else b for b in msg["content"]])
        out.append(msg)
    return out


def _input_item_chars(item):
    """Characters in one Responses input item (see responses_input)."""
    content = item.get("content")
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(len(b.get("text", "")) for b in content)
    return len(item.get("output") or item.get("arguments") or "")


def is_empty_truncated(response):
    """True when a response (live or batch-collected) was cut off at the
    output limit before the model wrote any text or tool call — typically
    a model that always thinks spending the whole budget on reasoning.

    The same test the chat path's _finalize applies inline (#366; it runs
    on the text after edge timestamps are stripped). Background jobs that
    see it save nothing and fail the job (#368)."""
    if not response.get("truncated"):
        return False
    return (not (response.get("content") or "").strip()
            and not response.get("tool_calls"))


def is_refused(response):
    """True when the model declined the request (#470): Anthropic
    stop_reason "refusal", an OpenAI refusal block or message.refusal. The
    text, if any, is an apology or a fragment, never the job's output, so a
    background job saves nothing from it whether it is empty or partial.
    Set on live and batch-collected results alike (#454)."""
    return bool(response.get("refused"))


class EmptyTruncatedOutputError(RuntimeError):
    """A background job refused its model output because it was cut off at
    the output limit: before any text (is_empty_truncated), or — for
    profile chunks and integration, where a partial profile would become
    the next base — anywhere (empty=False). The job saves nothing, so the
    previous version of what it maintains stays current, and fails; a
    later run tries again after a backoff (utils/refusal_backoff.py, #368:
    one retry after an hour, then stopped). The cost row for the call is
    still written."""

    def __init__(self, job, model_id=None, output_tokens=None, empty=True,
                 refused=False):
        self.job = job
        self.refused = refused
        where = "before any text" if empty else "mid-output"
        if refused:
            # The model declined (#470); counted like a cut-off output.
            super().__init__(
                f"{job}: the model refused the request "
                f"(model={model_id}, output_tokens={output_tokens}); "
                f"nothing was saved")
            return
        super().__init__(
            f"{job}: model output was cut off at the output limit {where} "
            f"(model={model_id}, output_tokens={output_tokens}); "
            f"nothing was saved")


# Sleeps before retrying a stream that failed mid-way (an error event
# after the 200, e.g. overloaded, or a dropped connection). The SDKs retry
# only the initial request; non-streamed calls used to get these failures
# as HTTP errors and retry them. Module-level so tests can zero them.
STREAM_RETRY_DELAYS = (2, 8)
_RETRYABLE_ANTHROPIC_ERROR_TYPES = frozenset({
    "overloaded_error", "api_error", "rate_limit_error"})
_RETRYABLE_OPENAI_ERROR_CODES = frozenset({
    "server_error", "rate_limit_exceeded"})


class OpenAIStreamError(RuntimeError):
    """A streamed OpenAI response that failed after the request was
    accepted: an ``error`` or ``response.failed`` event, or a stream that
    ended without a final response."""

    def __init__(self, message, code=None):
        super().__init__(f"OpenAI stream failed ({code}): {message}")
        self.code = code


class ProviderUnavailableError(RuntimeError):
    """A call that kept failing for a reason that is usually temporary —
    the provider overloaded, rate-limited or unreachable — on every retry:
    the SDK's own for the request, ours once the stream has started. The
    message is written for the user, as the node's error; the provider's
    own error is the ``__cause__``, for the logs."""

    def __init__(self, provider):
        super().__init__(
            f"The model provider ({provider}) couldn't complete this reply "
            "— it was overloaded, rate-limited or unreachable, and retrying "
            "didn't help — so this reply is empty. This is usually "
            "temporary: sending the same request again in a few minutes "
            "should work.")
        self.provider = provider


class ProviderAccountError(RuntimeError):
    """A call the provider refused for a reason on Loore's side that
    waiting won't fix (#369, #360): a spend limit or the provider's
    monthly cap, billing or credits, an API key that is invalid, revoked
    or without access, or a model id the provider doesn't serve.

    The message is written for the user, as the node's error, and names
    no provider; it is fixed per class (ModelUnavailableError has its
    own), so a copy Celery rebuilds from its args reads the same.
    ``provider``, ``kind``, ``model`` and ``key_role`` (which configured
    key: chat, train, batch or legacy; never the key itself) say what
    happened, for the admin alert (backend/utils/provider_alerts.py); the
    provider's own error is the ``__cause__``. Nothing retries it, and no
    other provider is tried in its place (voice review, Peter,
    2026-10-02)."""

    USER_MESSAGE = (
        "AI replies are temporarily unavailable. This is a problem on "
        "Loore's side, not yours, and it has been reported.")

    def __init__(self, provider=None, kind=None, model=None, key_role=None):
        super().__init__(self.USER_MESSAGE)
        self.provider = provider
        self.kind = kind
        self.model = model
        self.key_role = key_role


class ModelUnavailableError(ProviderAccountError):
    """The account failure ``model_not_found``: the provider doesn't serve
    the model id (retired, or the key has no access to it). Only calls
    that name this model fail, so the user is told to pick another one
    instead of that AI replies are unavailable (#406 review)."""

    USER_MESSAGE = ("This model isn't available any more. Choose another "
                    "model.")


def account_error_class(kind):
    """The ProviderAccountError class raised for an account failure of
    *kind*; its USER_MESSAGE is what the user reads."""
    return (ModelUnavailableError if kind == "model_not_found"
            else ProviderAccountError)


# Display names for the provider keys of SUPPORTED_MODELS, as the live
# calls pass them to _retry_mid_stream.
PROVIDER_NAMES = {"anthropic": "Anthropic", "openai": "OpenAI"}

# The account-failure kinds, in the words the admin alert uses.
ACCOUNT_FAILURE_KINDS = {
    "spend_limit": "a spend limit set in the provider's console was reached",
    "usage_cap": "the provider's own monthly usage cap was reached",
    "billing": "billing, credits or quota",
    "auth": "the API key is invalid, revoked or expired",
    "permission": "the API key has no access to this resource",
    "model_not_found": "the model id is unknown or no longer served",
}

# OpenAI error codes for an account that can't be billed for more calls.
# Source: OpenAI API docs, Guides → Error codes (2026-10): 429
# credit_balance_exhausted, organization_spend_limit_exceeded,
# project_spend_limit_exceeded, organization_usage_limit_exceeded, and
# "the broader error.type can still be insufficient_quota" (older
# responses also carry it as the code). model_not_found: the 404 for a
# model that "does not exist or you do not have access to it" (not in the
# docs' table; as raised by the SDK in langgenius/dify#13036 and
# Aider-AI/aider#2030).
_OPENAI_ACCOUNT_CODES = {
    "insufficient_quota": "billing",
    "credit_balance_exhausted": "billing",
    "organization_spend_limit_exceeded": "spend_limit",
    "project_spend_limit_exceeded": "spend_limit",
    "organization_usage_limit_exceeded": "usage_cap",
    "model_not_found": "model_not_found",
}


def _anthropic_error_object(exc):
    """The ``error`` object of an Anthropic error body ({type, message,
    details?}), or {}. The SDK keeps the whole body on the exception."""
    body = getattr(exc, "body", None)
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, dict) else {}


def _anthropic_account_kind(status, error, model_call):
    """Anthropic's account failures, from the HTTP status and the body's
    error object. A mid-stream error event has status 200, so the error
    type decides there. Sources: Claude API docs, API → Errors (HTTP
    errors) and Rate limits → Spend limits."""
    etype = error.get("type")
    message = error.get("message") or ""
    details = error.get("details")
    if etype == "invalid_request_error":
        # A spend limit set in the Console (organization or workspace):
        # a 400 whose message "begins `You have reached your specified API
        # usage limits`, or `You have reached your specified workspace API
        # usage limits`" (Rate limits → Setting your own spend limit).
        if message.startswith("You have reached your specified"):
            return "spend_limit"
        # Prepaid credits used up: a 400 with this message, not the 402
        # billing_error (continuedev/continue#5499, anthropics/claude-code
        # #54839).
        if message.startswith("Your credit balance is too low"):
            return "billing"
    # The usage tier's monthly spend cap: a 429 rate_limit_error marked
    # details.error_code == "enforced_spend_limit_reached", with no
    # retry-after (Rate limits → Reaching your spend cap).
    if (isinstance(details, dict)
            and details.get("error_code") == "enforced_spend_limit_reached"):
        return "usage_cap"
    # Errors → HTTP errors: 402 billing_error, 401 authentication_error,
    # 403 permission_error, 404 not_found_error.
    if etype == "billing_error" or status == 402:
        return "billing"
    if etype == "authentication_error" or status == 401:
        return "auth"
    if etype == "permission_error" or status == 403:
        return "permission"
    # A Messages request has a fixed path and no resource id in its URL,
    # so its 404 is the model id; a 404 elsewhere (a batch id) is not.
    if model_call and (etype == "not_found_error" or status == 404):
        return "model_not_found"
    return None


def _openai_account_kind(status, code, etype):
    """OpenAI's account failures, from the HTTP status (None for an error
    that arrived in the stream) and the error's code and type. Sources:
    OpenAI API docs, Guides → Error codes (401 authentication, 403
    permission, the 429 billing codes in _OPENAI_ACCOUNT_CODES)."""
    if code in _OPENAI_ACCOUNT_CODES:
        return _OPENAI_ACCOUNT_CODES[code]
    if etype == "insufficient_quota":
        return "billing"
    if status == 401:
        return "auth"
    if status == 403:
        return "permission"
    return None


def account_failure_kind(exc, model_call=True):
    """The kind of account failure *exc* is (a key of
    ACCOUNT_FAILURE_KINDS), or None for any other error. *model_call*:
    the request named a model (a Messages / Responses call or a batch
    submit), so an Anthropic 404 means the model id."""
    if isinstance(exc, anthropic.APIStatusError):
        return _anthropic_account_kind(
            exc.status_code, _anthropic_error_object(exc), model_call)
    if isinstance(exc, openai.APIStatusError):
        return _openai_account_kind(
            exc.status_code, getattr(exc, "code", None),
            getattr(exc, "type", None))
    if isinstance(exc, OpenAIStreamError) or _openai_mid_stream_error(exc):
        return _openai_account_kind(
            None, getattr(exc, "code", None), getattr(exc, "type", None))
    return None


def account_failure_kind_of_error(provider, status, error):
    """account_failure_kind for an error that arrives as data rather than
    as an exception: a batch request's error object ({type, code,
    message, details}) and its HTTP status (None when there is none)."""
    error = error if isinstance(error, dict) else {}
    if provider == "anthropic":
        return _anthropic_account_kind(status, error, model_call=True)
    return _openai_account_kind(status, error.get("code"), error.get("type"))


def provider_error_detail(exc):
    """What the provider said, for the admin alert: HTTP status, error
    type and code, message, request id. Account errors carry no user
    content."""
    body = getattr(exc, "body", None)
    body = body if isinstance(body, dict) else {}
    detail = {"status": getattr(exc, "status_code", None),
              "request_id": (getattr(exc, "request_id", None)
                             or body.get("request_id"))}
    if isinstance(exc, anthropic.APIError):
        error = _anthropic_error_object(exc)
        details = error.get("details")
        detail.update(
            type=error.get("type"),
            code=(details.get("error_code")
                  if isinstance(details, dict) else None),
            message=error.get("message") or str(exc))
    else:
        # The OpenAI SDK keeps the body's ``error`` object as the body.
        detail.update(type=getattr(exc, "type", None),
                      code=getattr(exc, "code", None),
                      message=body.get("message") or str(exc))
    return detail


def _key_role(provider, api_key):
    """The role of *api_key* among the configured keys (chat, train,
    batch, legacy; backend/utils/api_keys.api_key_role), or "unknown"
    outside an app context. Only the role leaves this function."""
    try:
        config = current_app.config
    except RuntimeError:  # outside an app context (a script)
        return "unknown"
    try:
        from backend.utils.api_keys import api_key_role
        return api_key_role(config, provider, api_key)
    except Exception:  # pragma: no cover — naming the key must not mask it
        logger.exception("Naming the %s key of an account failure failed",
                         provider)
        return "unknown"


def note_account_failure(exc, provider, model=None, model_call=True,
                         api_key=None):
    """If *exc* is an account failure, report it — one admin email and one
    Sentry event per cause per throttle window
    (backend/utils/provider_alerts.py) — and return the
    ProviderAccountError to raise in its place; otherwise None. *api_key*
    is the key the call used: the report names its role (chat, train,
    batch, legacy), never the key. Reporting never raises: a broken alert
    must not hide the failure itself."""
    kind = account_failure_kind(exc, model_call=model_call)
    if kind is None:
        return None
    err = account_error_class(kind)(
        provider, kind, model, _key_role(provider, api_key))
    try:
        from backend.utils.provider_alerts import report_account_failure
        report_account_failure(err, exc)
    except Exception:  # pragma: no cover — reporting must not mask it
        logger.exception("Reporting the %s account failure (%s) failed",
                         provider, kind)
    return err


def raise_for_account_failure(exc, provider, model=None, model_call=True,
                              api_key=None):
    """Raise ProviderAccountError from *exc* (reported, see
    note_account_failure) when *exc* is an account failure; otherwise
    return, for the caller to handle *exc* as before."""
    err = note_account_failure(exc, provider, model, model_call, api_key)
    if err is not None:
        raise err from exc


def _transient_request_error(exc):
    """A request-level failure that is usually temporary, raised once the
    SDK's own retries have run out: no connection (or a timeout), a 429
    rate limit, or a 5xx (Anthropic's 529 overload among them). A 429 for
    a spent budget is an account failure instead (account_failure_kind):
    it lasts until billing changes or the month resets."""
    if isinstance(exc, (anthropic.APIConnectionError,
                        openai.APIConnectionError)):
        return True
    if not isinstance(exc, (anthropic.APIStatusError, openai.APIStatusError)):
        return False
    if account_failure_kind(exc) is not None:
        return False
    return exc.status_code == 429 or exc.status_code >= 500


def _openai_mid_stream_error(exc):
    """An OpenAI error the SDK raised while reading a stream: an event
    whose data carries an ``error`` becomes a plain APIError (no HTTP
    status). Errors a non-streamed call got as a 400 — a context overflow
    among them — can arrive this way once the request has been accepted."""
    return (isinstance(exc, openai.APIError)
            and not isinstance(exc, (openai.APIStatusError,
                                     openai.APIConnectionError)))


def _openai_request_error(exc):
    """An error about the request itself, wherever it arrived: a 400
    before the stream starts, or, once the stream has started, an error
    the SDK raised from an event or a ``response.failed`` event."""
    return (isinstance(exc, (openai.BadRequestError, OpenAIStreamError))
            or _openai_mid_stream_error(exc))


def policy_block_code(exc):
    """The provider's code when *exc* is a request its content-policy
    filter blocked (llm_batch.OPENAI_POLICY_BLOCK_CODES, e.g. bio_policy):
    a live OpenAI call's 400 or failed stream, or a batch item's
    BatchItemPolicyBlocked. None for any other error. Such a request is
    never sent again automatically (Peter, 2026-11-04)."""
    if isinstance(exc, BatchItemPolicyBlocked):
        return exc.code
    if isinstance(exc, (openai.APIError, OpenAIStreamError)):
        code = getattr(exc, "code", None)
        if is_policy_block(code):
            return code
    return None


def _retryable_stream_error(exc):
    """A failure that happened after the stream started, which the SDK does
    not retry: a raw transport error from reading the body, an Anthropic
    SSE error event (raised as APIStatusError with the stream's 200
    status), or an OpenAI failure event with a transient code. An account
    failure (a spent budget among them) is never retried, whichever way
    it arrives."""
    if isinstance(exc, httpx.TransportError):
        return True
    if account_failure_kind(exc) is not None:
        return False
    if (isinstance(exc, anthropic.APIStatusError)
            and exc.status_code == 200 and isinstance(exc.body, dict)):
        error = exc.body.get("error") or {}
        return error.get("type") in _RETRYABLE_ANTHROPIC_ERROR_TYPES
    if isinstance(exc, OpenAIStreamError) or _openai_mid_stream_error(exc):
        return exc.code in _RETRYABLE_OPENAI_ERROR_CODES
    return False


class StreamListener:
    """Receives a reply while it streams (#367). The provider calls these
    from the thread running the call, in order; the defaults ignore
    everything, so a listener overrides only what it needs.

    - on_text(text): a piece of the reply's visible text. Joined, the
      pieces are the reply's final ``content`` (thinking is never sent).
    - on_tool_call(name): the model has started a tool call. The text
      before it is complete; the call's input is still streaming.
    - on_restart(): a mid-stream failure is about to be retried from
      scratch, so the text sent so far will be written again. Return
      False to refuse (e.g. it has already been spoken); the call then
      raises ProviderUnavailableError instead of retrying.
    - on_event(event): every event of the provider's stream, as it came,
      before the calls above (optional: a listener need not have it). A
      listener ends the call by raising here (a live call that was
      stopped, utils/live_call_reply): the connection is closed."""

    def on_text(self, text):
        pass

    def on_tool_call(self, name):
        pass

    def on_restart(self):
        return True


class CallDeadlinePassed(Exception):
    """A call given a deadline (get_completion's *deadline*) was still
    streaming when it passed: it stops at its next stream event."""


def _tell_event(listener, event):
    """StreamListener.on_event, for a listener that has it."""
    on_event = getattr(listener, "on_event", None)
    if on_event is not None:
        on_event(event)


def _past(deadline):
    return deadline is not None and time.monotonic() >= deadline


def _retry_mid_stream(call, provider, listener=None, model=None,
                      api_key=None, deadline=None):
    """Run ``call`` (one streamed request, collected to its final result),
    retrying mid-stream failures per STREAM_RETRY_DELAYS. Request-level
    errors are left to the SDK's own retries so the two don't stack. A
    temporary failure that outlasts either kind of retry raises
    ProviderUnavailableError instead of the provider's raw error, which
    would otherwise reach the user as is; an account failure raises
    ProviderAccountError at once, reported to the admin (*model*, the
    API model id, and the role of *api_key* go in the report). A retry
    restarts the reply, so a *listener* is asked first
    (StreamListener.on_restart). With a *deadline* (time.monotonic())
    no retry starts, or waits, past it."""
    for retry_delay in (*STREAM_RETRY_DELAYS, None):
        try:
            return call()
        except Exception as e:
            raise_for_account_failure(e, provider, model, api_key=api_key)
            if _transient_request_error(e):
                # The SDK has already retried it; not again here.
                raise ProviderUnavailableError(provider) from e
            if not _retryable_stream_error(e):
                raise
            if retry_delay is None or (
                    deadline is not None
                    and time.monotonic() + retry_delay >= deadline):
                raise ProviderUnavailableError(provider) from e
            if listener is not None and not listener.on_restart():
                logger.warning(
                    "%s stream failed mid-way (%s); not retrying: the "
                    "reply so far can't be taken back", provider, e)
                raise ProviderUnavailableError(provider) from e
            logger.warning(
                "%s stream failed mid-way (%s); retrying in %ss",
                provider, e, retry_delay)
            time.sleep(retry_delay)


def _openai_final_response(client, kwargs, listener=None, deadline=None):
    """Send a Responses API call as a stream and return its final Response
    — the same object a non-streamed create() returns, carried by the
    terminal event. Streaming keeps data flowing on a long generation
    instead of one silent wait for the whole reply; a *listener* also gets
    the text and tool-call starts as they arrive (#367)."""
    with client.responses.create(**kwargs, stream=True) as stream:
        for event in stream:
            if _past(deadline):
                raise CallDeadlinePassed()
            if listener is not None:
                _tell_event(listener, event)
                if event.type == "response.output_text.delta":
                    listener.on_text(event.delta)
                elif (event.type == "response.output_item.added"
                      and getattr(event.item, "type", None)
                      == "function_call"):
                    listener.on_tool_call(event.item.name)
            if event.type in ("response.completed", "response.incomplete"):
                return event.response
            if event.type == "response.failed":
                error = getattr(event.response, "error", None)
                raise OpenAIStreamError(
                    getattr(error, "message", "response failed"),
                    getattr(error, "code", None))
            if event.type == "error":
                raise OpenAIStreamError(event.message, event.code)
    raise OpenAIStreamError("stream ended without a final response")


def _anthropic_event_to_listener(event, listener):
    """Pass one raw Anthropic stream event on to a StreamListener. Only
    the raw events: the SDK also yields derived ones ("text", "thinking",
    ...), which would repeat the text."""
    if event.type == "content_block_delta":
        if getattr(event.delta, "type", None) == "text_delta":
            listener.on_text(event.delta.text)
    elif event.type == "content_block_start":
        if getattr(event.content_block, "type", None) == "tool_use":
            listener.on_tool_call(event.content_block.name)


def _keepalive_socket_options():
    """TCP keepalive for an OpenAI connection that may carry no bytes for
    minutes: a reasoning phase sends no stream events (~55 reasoning
    tokens/s, so a phase using the whole 32k budget stays silent for up to
    ~10 min — within the SDK's 600 s read timeout). GCP's VPC firewall
    drops the tracked state of a connection idle for 10 minutes, after
    which the rest of the reply can't get back and the call hangs until
    that read timeout. Probes every 60 s keep it tracked. The Anthropic
    SDK sets the same options on its own client; the OpenAI SDK sets
    none."""
    options = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, True)]
    for name, value in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 60),
                        ("TCP_KEEPCNT", 5)):
        const = getattr(socket, name, None)
        if const is not None:
            options.append((socket.IPPROTO_TCP, const, value))
    return options


def model_input_cap(model_cfg, max_output_tokens=None, price_tier=True):
    """Input tokens one prompt may carry on this model — the tightest of:

    - the context window minus the output reserve (both labs count input
      and output in one window);
    - ``max_input_tokens``, the provider's hard input ceiling where it is
      below that (OpenAI reserves its full 128k max output out of the
      window whatever you request, so a 1.05M-window model takes 922k);
    - ``long_context_threshold``, the pricing tier above which the whole
      request is repriced (OpenAI: 272k input → ×2 input, ×1.5 output).
      The profile pipeline never plans a prompt across it (#259), nor
      does a Glean (#733: ca_feed.glean_prompt_budget).
      ``price_tier=False`` leaves it out, for a job that reads the whole
      archive in one call (intentions).
    """
    cfg = model_cfg or {}
    out = min(max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS,
              cfg.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS))
    cap = cfg.get("context_window", 200_000) - out
    keys = ("max_input_tokens", "long_context_threshold") if price_tier \
        else ("max_input_tokens",)
    for key in keys:
        value = cfg.get(key)
        if value:
            cap = min(cap, int(value))
    return cap


def _cache_diagnostics(response):
    """OpenAI's prompt_cache_diagnostics off a Responses API response, as a
    plain dict with the four documented keys, or None when the response
    has none (#348). The SDK keeps the untyped field as a dict; a later
    SDK that types it gives an object, so both are read."""
    raw = getattr(response, "prompt_cache_diagnostics", None)
    if raw is None:
        return None

    def get(key):
        if isinstance(raw, dict):
            return raw.get(key)
        return getattr(raw, key, None)

    diag_type = get("type")
    if not diag_type:
        return None
    return {
        "type": diag_type,
        "reason": get("reason"),
        "comparison_reusable_tokens": get("comparison_reusable_tokens"),
        "cache_missed_tokens": get("cache_missed_tokens"),
    }


class PromptTooLongError(Exception):
    """Raised when the prompt exceeds the model's context window."""

    def __init__(self, actual_tokens: int, max_tokens: int, original_error=None):
        self.actual_tokens = actual_tokens
        self.max_tokens = max_tokens
        self.original_error = original_error
        super().__init__(
            f"Prompt too long: {actual_tokens} tokens > {max_tokens} maximum"
        )


def _timeout_kwargs(request_timeout):
    """SDK client options for a request that must end within
    *request_timeout* seconds: that timeout and no SDK retries. Nothing
    without one."""
    if not request_timeout:
        return {}
    return {"timeout": float(request_timeout), "max_retries": 0}


# The effort of one answer, sent as a system message in the conversation
# (docs: "Per-message effort", beta since 2026-07-01).
PER_MESSAGE_EFFORT_BETA = "mid-conversation-output-config-2026-07-01"


class LLMProvider:
    """Unified interface for multiple LLM providers"""

    @staticmethod
    def get_completion(model_id: str, messages: list, api_keys: dict,
                       max_tokens: int = None, tools: list = None,
                       prompt_cache_key: str = None,
                       output_schema: dict = None,
                       cache_comparison_response_id: str = None,
                       listener: StreamListener = None,
                       output_schema_name: str = None,
                       user_id: int = None,
                       reasoning_effort: str = None,
                       one_shot: bool = False,
                       request_timeout: float = None,
                       explicit_cache: bool = False,
                       deadline: float = None,
                       effort: str = None,
                       turn_effort: str = None) -> dict:
        """
        Generate a completion using the specified model.

        Args:
            model_id: Internal model identifier (e.g., "gpt-5", "claude-sonnet-4.5")
            messages: List of message dicts in OpenAI format
            api_keys: Dict with "openai" and "anthropic" keys
            max_tokens: Optional max output tokens (overrides provider default)
            tools: Optional list of tool definitions (Anthropic format)
            output_schema: Optional JSON schema the reply must match
                (structured output; the same shape the batch path takes)
            output_schema_name: Optional name for that schema; OpenAI
                requires one (default "feed_reply"), Anthropic takes none
            cache_comparison_response_id: Optional id of an earlier OpenAI
                response to compare the prompt cache against (#348). Sent
                only to models with "cache_diagnostics" in their config;
                ignored for every other model.
            listener: Optional StreamListener that gets the reply's text
                and tool-call starts while it streams (#367). The return
                value is the same with or without one.
            reasoning_effort: Optional OpenAI "reasoning.effort" (as a
                batch merge request sends it, profile_windows._request);
                None keeps the model's default. Ignored for Anthropic.
            user_id: The Loore user the call is made for. OpenAI calls
                carry its safety identifier (utils/safety_identifier.py);
                None sends the system one.
            one_shot: True for a request no later request starts with
                the same prefix (a digest, a profile build, ...): it asks
                OpenAI for no prompt cache, so it pays no cache write
                (#803, utils/one_shot_cache.py). Sent only to models that
                take the option; ignored for every other model and for
                Anthropic. A conversation turn never sets it.
            request_timeout: Optional seconds the provider's SDK may take
                for the request, with no SDK retries (the news glean's
                scoring calls end by their deadline). None keeps the SDK's
                own timeout and retries.
            deadline: Optional time.monotonic() value the call must not
                outlast: no mid-stream retry starts or waits past it, and a
                stream still running stops (CallDeadlinePassed) at its first
                event after it. A stall in between ends at the per-read
                *request_timeout*.
            effort: Optional effort for a model that takes one: Anthropic's
                output_config.effort, OpenAI's reasoning.effort (when
                *reasoning_effort* is not given). Both count their thinking
                or reasoning against *max_tokens*. The caller reads which
                value a model takes from its SUPPORTED_MODELS entry
                ("lowest_effort").
            turn_effort: Optional other effort for this one answer, where
                the conversation's requests are sent with *effort*. A
                Claude model with "per_message_effort" gets it as a system
                message at the prompt's end, and *effort* stays as it is,
                so the prompt cache still matches; any other model gets it
                in place of *effort*.
            explicit_cache: True for a request whose messages mark where
                its shared prefix ends (CACHE_BREAKPOINT_KEY on a text
                block): it asks OpenAI for explicit cache mode, so only
                that prefix is written and the next calls read it (the
                news glean's scoring calls). Sent only to models that take
                prompt_cache_options; for any other model, and for
                Anthropic, the markers are dropped.

        Returns:
            Dict with:
                - content (str): The generated text
                - total_tokens (int): Total tokens used
                - tool_calls (list): Tool call results [{id, name, input}]
                - response_id (str): OpenAI only, the response's id
                - cache_diagnostics (dict): OpenAI only, when a comparison
                  id was sent and the response carried a verdict

        Raises:
            ValueError: If model is unsupported or provider is unknown
        """
        config = current_app.config["SUPPORTED_MODELS"].get(model_id)
        if not config:
            raise ValueError(f"Unsupported model: {model_id}")

        provider = config["provider"]
        api_model = config["api_model"]

        model_max = config.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS)
        if max_tokens is None:
            max_tokens = min(model_max, DEFAULT_MAX_OUTPUT_TOKENS)
        else:
            max_tokens = min(max_tokens, model_max, DEFAULT_MAX_OUTPUT_TOKENS)

        explicit = explicit_cache and takes_prompt_cache_options(config)
        if not explicit:
            messages = _without_cache_breakpoints(messages)
        if turn_effort and not config.get("per_message_effort"):
            effort, turn_effort = turn_effort, None
        if provider == "openai":
            if not config.get("cache_diagnostics"):
                cache_comparison_response_id = None
            return LLMProvider._call_openai(
                api_model, messages, api_keys["openai"], max_tokens,
                tools=tools, prompt_cache_key=prompt_cache_key,
                context_window=config.get("context_window"),
                output_schema=output_schema,
                cache_comparison_response_id=cache_comparison_response_id,
                listener=listener, output_schema_name=output_schema_name,
                user_id=user_id,
                reasoning_effort=reasoning_effort or effort,
                no_prompt_cache=(one_shot
                                 and takes_prompt_cache_options(config)),
                request_timeout=request_timeout,
                explicit_cache=explicit, deadline=deadline)
        elif provider == "anthropic":
            return LLMProvider._call_anthropic(
                api_model, messages, api_keys["anthropic"], max_tokens,
                tools=tools, output_schema=output_schema,
                listener=listener, request_timeout=request_timeout,
                deadline=deadline, effort=effort,
                **({"turn_effort": turn_effort} if turn_effort else {}))
        else:
            raise ValueError(f"Unknown provider: {provider}")

    @staticmethod
    def _call_openai(model: str, messages: list, api_key: str,
                     max_tokens: int = None, tools: list = None,
                     prompt_cache_key: str = None,
                     context_window: int = None,
                     output_schema: dict = None,
                     cache_comparison_response_id: str = None,
                     listener: StreamListener = None,
                     output_schema_name: str = None,
                     user_id: int = None,
                     reasoning_effort: str = None,
                     no_prompt_cache: bool = False,
                     request_timeout: float = None,
                     explicit_cache: bool = False,
                     deadline: float = None) -> dict:
        """
        Call OpenAI via the Responses API (/v1/responses).

        Migrated from /v1/chat/completions because that endpoint rejects
        function tools while model-default reasoning is active (400 on
        gpt-5.6-sol); the Responses API supports reasoning + tools
        together, so reasoning stays at the model's default here.

        Args:
            model: OpenAI model name (e.g., "gpt-5.6-sol")
            messages: List of message dicts in OpenAI chat format
            api_key: OpenAI API key
            tools: Optional tool definitions (Anthropic format, converted here)
            context_window: Model context window, used to report a context
                overflow when the API error carries no token counts
            cache_comparison_response_id: baseline response id for Prompt
                Cache Diagnostics (#348); the caller has checked the model
                supports it
            user_id: the Loore user the call is for: the request carries
                its safety identifier, and a content-policy block is
                reported under it
            no_prompt_cache: a one-shot request asks for no prompt cache
                (#803); the caller has checked the model takes the option

        Returns:
            Dict with content, total_tokens, and tool_calls
        """
        # Convert chat-format messages to Responses input items (text by
        # role, and the tool channel's blocks as function call items).
        input_items = responses_input(messages)

        kwargs = dict(
            model=model,
            input=input_items,
            max_output_tokens=max_tokens or DEFAULT_MAX_OUTPUT_TOKENS,
            # The Responses API defaults to store=True (response persisted
            # on OpenAI's side); chat completions didn't store — keep that.
            store=False,
            # Which Loore user the request is for, as a keyed hash, so
            # OpenAI can act on that user rather than the whole account
            # (Peter, 2026-11-04). A typed parameter from openai 1.99 on
            # (the pin is >=2.44).
            safety_identifier=openai_safety_identifier(user_id),
        )
        # #189: a stable per-conversation key improves OpenAI's automatic
        # prefix-cache routing (best-effort; no behavior change otherwise).
        if prompt_cache_key:
            kwargs["prompt_cache_key"] = prompt_cache_key
        # Only when asked (a merge, as its batch request): every other
        # call keeps the model's default reasoning.
        if reasoning_effort:
            kwargs["reasoning"] = {"effort": reasoning_effort}

        # Convert Anthropic-format tools to Responses format (flat, not
        # nested under "function"). strict mode would reject our schemas
        # (it requires all-required + additionalProperties: false).
        if tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool.get("input_schema", {}),
                    "strict": False,
                }
                for tool in tools
            ]
        if output_schema:
            kwargs["text"] = {"format": {
                "type": "json_schema",
                "name": output_schema_name or "feed_reply",
                "schema": output_schema, "strict": True}}

        # prompt_cache_options: the SDK pin (<3) has no typed parameter,
        # so it goes in the request body as is. #803: a one-shot request
        # asks for no cache (explicit mode, no breakpoints). #348: Prompt
        # Cache Diagnostics; the verdict comes back as an untyped field on
        # the response. A call without either sends no such field.
        cache_options = {}
        if no_prompt_cache:
            cache_options.update(ONE_SHOT_CACHE_OPTIONS)
        elif explicit_cache:
            cache_options.update(EXPLICIT_CACHE_OPTIONS)
        if cache_comparison_response_id:
            cache_options["comparison_response_id"] = \
                cache_comparison_response_id
        if cache_options:
            kwargs["extra_body"] = {"prompt_cache_options": cache_options}

        def _send():
            # The HTTP client is ours, so we close it: the SDK closes only
            # a client it created itself, and only once it is garbage
            # collected.
            with openai.DefaultHttpxClient(
                    transport=httpx.HTTPTransport(
                        socket_options=_keepalive_socket_options())
            ) as http_client:
                client = OpenAI(api_key=api_key, http_client=http_client,
                                **_timeout_kwargs(request_timeout))
                # A call without a deadline is collected as before.
                def collect():
                    if deadline is None:
                        return _openai_final_response(client, kwargs,
                                                      listener)
                    return _openai_final_response(client, kwargs, listener,
                                                  deadline=deadline)
                return _retry_mid_stream(
                    collect,
                    "OpenAI", listener, model=model, api_key=api_key,
                    deadline=deadline)

        # A request error arrives as a 400 before the stream starts, or
        # after it as an error the SDK raises or a response.failed event
        # (_openai_request_error); all are handled the same way.
        try:
            try:
                response = _send()
            except (openai.APIError, OpenAIStreamError) as e:
                if not _openai_request_error(e):
                    raise
                # Analytics must never cost a turn, nor the cache saving a
                # job: if OpenAI rejects the option itself, send the call
                # again without it.
                about = f"{getattr(e, 'param', None) or ''} {e}"
                if ("extra_body" not in kwargs
                        or not ("prompt_cache" in about
                                or "comparison_response" in about)):
                    raise
                # A one-shot request then pays the cache write again: an
                # error, so it shows (#803).
                (logger.error if no_prompt_cache else logger.warning)(
                    "OpenAI rejected prompt_cache_options (model=%s); "
                    "retrying without them: %s", model, e)
                kwargs.pop("extra_body")
                response = _send()
        except (openai.APIError, OpenAIStreamError) as e:
            if not _openai_request_error(e):
                raise
            code = policy_block_code(e)
            if code:
                # Final: the callers never send it again on their own.
                report_policy_block(user_id, code, model, "live call")
                raise
            mapped = LLMProvider._openai_overflow_error(
                e, input_items, context_window)
            if mapped is e:
                raise
            raise mapped from e

        content = ""
        refused = False
        tool_calls = []
        for item in response.output:
            if item.type == "message":
                for block in item.content:
                    # A Responses API refusal is a content block of type
                    # "refusal" (its text in .refusal), not output_text.
                    if getattr(block, "type", None) == "refusal":
                        refused = True
                        continue
                    text = getattr(block, "text", None)
                    if text:
                        content += text
            elif item.type == "function_call":
                tool_calls.append({
                    "id": item.call_id,
                    "name": item.name,
                    "input": json.loads(item.arguments),
                })

        status = response.status
        incomplete_reason = getattr(
            getattr(response, "incomplete_details", None), "reason", None)
        truncated = (status == "incomplete"
                     and incomplete_reason == "max_output_tokens")
        logger.info(f"OpenAI API response: model={model}, input_tokens={response.usage.input_tokens}, output_tokens={response.usage.output_tokens}, status={status}")
        if truncated:
            logger.warning(f"OpenAI response truncated (max_tokens reached): model={model}, output_tokens={response.usage.output_tokens}")

        # #189: OpenAI auto-caches >=1024-token prefixes; cached_tokens is
        # the cached SUBSET of input_tokens (unlike Anthropic's disjoint
        # counters) and is billed at a discount we must account for.
        details = getattr(response.usage, "input_tokens_details", None)
        cached_tokens = getattr(details, "cached_tokens", 0) or 0
        # #286: GPT-5.6+ also reports the tokens WRITTEN to the cache this
        # call (billed at 1.25x). Like cached_tokens it is a subset of
        # input_tokens, hence the distinct key — never the Anthropic-style
        # disjoint cache_creation_input_tokens.
        cache_write_tokens = getattr(details, "cache_write_tokens", 0) or 0
        if cached_tokens or cache_write_tokens:
            logger.info(
                f"OpenAI prompt cache: cached={cached_tokens} "
                f"written={cache_write_tokens} of "
                f"{response.usage.input_tokens} input tokens")

        result = {
            "content": content,
            "total_tokens": response.usage.total_tokens,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "cached_tokens": cached_tokens,
            "cache_write_subset_tokens": cache_write_tokens,
            "tool_calls": tool_calls,
            "truncated": truncated,
            "refused": refused,
            "response_id": getattr(response, "id", None),
        }
        # Whether the comparison actually went out (it is dropped on the
        # retry above), so a row never claims a baseline it did not send.
        comparison_sent = bool(cache_comparison_response_id) \
            and "extra_body" in kwargs
        result["cache_comparison_sent"] = comparison_sent
        if comparison_sent:
            diagnostics = _cache_diagnostics(response)
            if diagnostics:
                result["cache_diagnostics"] = diagnostics
        return result

    @staticmethod
    def _openai_overflow_error(e, input_items, context_window):
        """
        Map an OpenAI request error (a 400, or the same error delivered in
        the stream — see _openai_request_error) to PromptTooLongError when
        it is a context overflow; otherwise return the original error to
        re-raise.

        The Responses API's overflow error may carry no token counts
        (unlike chat completions), so when the message has none we fall
        back to a chars/4 estimate of the input and the configured context
        window — reduce_export_tokens only needs a sensible ratio.
        """
        error_msg = str(e)
        match = re.search(
            r'maximum context length is (\d+) tokens.*?resulted in (\d+) tokens',
            error_msg
        )
        if match:
            return PromptTooLongError(
                int(match.group(2)), int(match.group(1)), e)

        code = getattr(e, "code", None)
        overflow = (code == "context_length_exceeded"
                    or "exceeds the context window" in error_msg)
        if overflow and context_window:
            input_chars = sum(_input_item_chars(m) for m in input_items)
            estimated_tokens = max(input_chars // 4, context_window + 1)
            return PromptTooLongError(estimated_tokens, context_window, e)
        return e

    @staticmethod
    def _to_anthropic_params(messages: list):
        """OpenAI-style messages -> (system_param, anthropic_messages).

        System messages collapse into the separate 'system' parameter.
        Content blocks are passed through as-is (#187): block boundaries
        and any cache_control markers placed upstream must survive —
        flattening to a string would erase the cache breakpoints.
        """
        system_messages = [m for m in messages if m.get("role") == "system"]
        system_text = "\n\n".join([
            m["content"][0]["text"] if isinstance(m.get("content"), list) else m["content"]
            for m in system_messages
            if m.get("content")
        ])
        anthropic_messages = []
        for msg in messages:
            if msg["role"] in ["user", "assistant"]:
                content = msg["content"]
                if isinstance(content, list) and len(content) > 0:
                    # Text blocks, and the tool channel's blocks (#604),
                    # pass through as they are.
                    first = content[0]
                    if not (isinstance(first, dict)
                            and ("text" in first
                                 or first.get("type") in TOOL_BLOCK_TYPES)):
                        content = str(content)
                anthropic_messages.append({
                    "role": msg["role"],
                    "content": content
                })
        system_param = [{"type": "text", "text": system_text}] if system_text else []
        return system_param, anthropic_messages

    @staticmethod
    def count_tokens(model_id: str, messages: list, api_keys: dict) -> int:
        """Input token count for `messages` as they would be sent by
        get_completion, so callers can size a request BEFORE submitting —
        instead of burning a billed sync probe or a batch round-trip on
        an overflow rejection. Returns None when counting isn't possible
        (unknown provider, tiktoken unavailable/failed).

        Anthropic: exact — the free, unbilled /v1/messages/count_tokens
        endpoint. OpenAI: an estimate — client-side tiktoken (OpenAI has
        no counting endpoint); a model tiktoken doesn't know falls back
        to o200k_base, which can drift on new tokenizers. Callers MUST
        keep their prompt-too-long retry machinery as the backstop for
        that drift — this is a sizing aid, not a guarantee.
        """
        config = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id)
        if not config:
            raise ValueError(f"Unsupported model: {model_id}")
        if config["provider"] == "anthropic":
            try:
                # No SDK retries: this is a sizing aid — better to return
                # None fast (callers keep their overflow backstops) than
                # stall a build behind connection-error backoff. The
                # client is closed after the count: a profile pass counts
                # many windows, and each unclosed client kept its
                # connection open until garbage collection (#633).
                with soft_limit.passes(), Anthropic(
                        api_key=api_keys["anthropic"], max_retries=0,
                        **soft_limit.client_kwargs(anthropic)) as client:
                    system_param, anthropic_messages = \
                        LLMProvider._to_anthropic_params(messages)
                    return client.messages.count_tokens(
                        model=config["api_model"],
                        system=system_param,
                        messages=anthropic_messages,
                    ).input_tokens
            except Exception as e:
                # The task's soft time limit is not a failed count: it
                # stops the task (utils/soft_limit).
                soft_limit.reraise(e)
                logger.warning(
                    "count_tokens failed for %s; caller falls back to its "
                    "estimate", model_id, exc_info=True)
                return None
        if config["provider"] == "openai":
            try:
                import tiktoken
                try:
                    enc = tiktoken.encoding_for_model(config["api_model"])
                except KeyError:
                    enc = tiktoken.get_encoding("o200k_base")
                total = 0
                for m in messages:
                    text = message_text(m)
                    # disallowed_special=(): user corpora may contain
                    # literal special-token strings; count them as text
                    # rather than raising.
                    total += len(enc.encode(text, disallowed_special=()))
                    total += 4  # per-message wrapper overhead (approx.)
                return total
            except Exception as e:
                soft_limit.reraise(e)
                logger.warning(
                    "tiktoken count failed for %s; caller falls back to "
                    "its estimate", model_id, exc_info=True)
                return None
        return None

    @staticmethod
    def _call_anthropic(model: str, messages: list, api_key: str,
                        max_tokens: int = None, tools: list = None,
                        output_schema: dict = None,
                        listener: StreamListener = None,
                        request_timeout: float = None,
                        deadline: float = None,
                        effort: str = None,
                        turn_effort: str = None) -> dict:
        """
        Call Anthropic API with the given model and messages.

        Converts OpenAI-style messages to Anthropic format:
        - System messages go in a separate 'system' parameter
        - Messages must alternate between 'user' and 'assistant'

        Args:
            model: Anthropic model name (e.g., "claude-sonnet-4-5-20250929")
            messages: List of message dicts in OpenAI format
            api_key: Anthropic API key
            tools: Optional tool definitions (Anthropic format)

        Returns:
            Dict with content, total_tokens, and tool_calls
        """
        client = Anthropic(api_key=api_key,
                           **_timeout_kwargs(request_timeout))

        system_param, anthropic_messages = \
            LLMProvider._to_anthropic_params(messages)

        if max_tokens is None:
            max_tokens = DEFAULT_MAX_OUTPUT_TOKENS

        # Log the actual API call details
        total_input_chars = sum(
            len(message_text(m)) for m in anthropic_messages)
        logger.info(f"Anthropic API call: model={model}, num_messages={len(anthropic_messages)}, total_input_chars={total_input_chars}, max_tokens={max_tokens}")

        kwargs = dict(
            model=model,
            max_tokens=max_tokens,
            system=system_param,
            messages=anthropic_messages,
        )
        if tools:
            kwargs["tools"] = tools
        if output_schema:
            kwargs["output_config"] = {
                "format": {"type": "json_schema", "schema": output_schema}}
        if effort:
            kwargs.setdefault("output_config", {})["effort"] = effort
        if turn_effort:
            # Per-message effort: directly after the last user turn, so
            # the answer to it uses the new level.
            kwargs["messages"] = anthropic_messages + [
                {"role": "system", "content": [],
                 "output_config": {"effort": turn_effort}}]
            kwargs["extra_headers"] = {
                "anthropic-beta": PER_MESSAGE_EFFORT_BETA}

        try:
            # Streamed, then collected into the same Message create()
            # returns: the SDK refuses a non-streaming request whose
            # max_tokens implies >10 minutes (~21k tokens), and a streamed
            # connection stays alive through a long thinking phase instead
            # of idling toward a timeout. A listener reads it live (#367).
            def _collect():
                with client.messages.stream(**kwargs) as stream:
                    if listener is not None or deadline is not None:
                        for event in stream:
                            if _past(deadline):
                                raise CallDeadlinePassed()
                            if listener is not None:
                                _tell_event(listener, event)
                                _anthropic_event_to_listener(event, listener)
                    return stream.get_final_message()

            response = _retry_mid_stream(_collect, "Anthropic", listener,
                                         deadline=deadline,
                                         model=model, api_key=api_key)
        except anthropic.BadRequestError as e:
            error_msg = str(e)
            match = re.search(
                r'prompt is too long: (\d+) tokens > (\d+) maximum',
                error_msg
            )
            if match:
                actual_tok = int(match.group(1))
                max_tok = int(match.group(2))
                raise PromptTooLongError(actual_tok, max_tok, e) from e
            if turn_effort and "effort" in error_msg:
                # The beta is not taken (any more): the answer matters more
                # than the cache.
                logger.warning("Per-message effort refused for %s; asking "
                               "with the request's own effort", model)
                return LLMProvider._call_anthropic(
                    model, messages, api_key, max_tokens, tools=tools,
                    output_schema=output_schema, listener=listener,
                    request_timeout=request_timeout, deadline=deadline,
                    effort=turn_effort)
            raise

        # Extract text content and tool calls from response
        content = ""
        tool_calls = []
        for block in response.content:
            if hasattr(block, "text"):
                content += block.text
            elif block.type == "tool_use":
                tool_calls.append({
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                })

        # Calculate total tokens (Anthropic reports input/output separately)
        total_tokens = response.usage.input_tokens + response.usage.output_tokens
        stop_reason = response.stop_reason
        truncated = stop_reason in TRUNCATED_STOP_REASONS
        logger.info(f"Anthropic API response: model={model}, input_tokens={response.usage.input_tokens}, output_tokens={response.usage.output_tokens}, stop_reason={stop_reason}")
        if truncated:
            logger.warning(f"Anthropic response truncated ({stop_reason}): model={model}, output_tokens={response.usage.output_tokens}")

        cache_read = getattr(response.usage, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(
            response.usage, "cache_creation_input_tokens", 0) or 0
        if cache_read or cache_write:
            logger.info(
                f"Anthropic prompt cache: read={cache_read} "
                f"write={cache_write} uncached={response.usage.input_tokens}")

        return {
            "content": content,
            "total_tokens": total_tokens,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write,
            "tool_calls": tool_calls,
            "truncated": truncated,
            # The model declined (#454): the text is a refusal, not an answer.
            "refused": stop_reason == "refusal",
        }


def fit_by_count(model_id, api_keys, limit, budget, build_fn,
                 corpus_tokens=None, max_rounds=4, safety=0.99,
                 min_budget=10_000, first_built=None, strict=True):
    """Size a prompt BEFORE sending it: build at `budget`, count the real
    tokens (LLMProvider.count_tokens — exact on Anthropic, tiktoken
    estimate on OpenAI), and while the count exceeds `limit`, shrink the
    budget by the reported ratio and rebuild. Rebuilding a large export
    costs minutes on a 1M-token corpus, so the ratio-based shrink is
    expected to converge in one rebuild; extra rounds only run if a
    re-render measures unexpectedly hot.

    Args:
        limit: max input tokens (context window minus the output budget).
        budget: initial export budget in the caller's stored-token units;
                None means "build everything".
        build_fn: build_fn(budget) -> a truthy tuple whose FIRST element
                  is the messages list (callers append their own extras),
                  or None/falsy when the user has no data.
        corpus_tokens: the corpus's stored-token sum. The shrink scales
                  min(budget, corpus) — scaling a budget larger than the
                  corpus is a no-op that re-renders the identical export.
        first_built: optional already-built result for round 1, so a
                  caller that built the prompt to make other decisions
                  doesn't pay a duplicate build.

    Returns (built, budget, real_tokens). built is None when build_fn
    produced nothing; real_tokens is None when counting was unavailable —
    the caller's prompt-too-long retry machinery remains the backstop.
    Raises PromptTooLongError when still over the limit after max_rounds;
    with ``strict=False`` it returns the last build instead (real_tokens
    then exceeds ``limit``; ``budget`` is the next budget it would have
    tried, not the one that build rendered at) so a caller with its own
    call-time backstop keeps the closest-fitting build rather than none.
    """
    real = None
    for i in range(max_rounds):
        if i == 0 and first_built is not None:
            built = first_built
        else:
            built = build_fn(budget)
        if not built:
            return None, budget, None
        real = LLMProvider.count_tokens(model_id, built[0], api_keys)
        if not isinstance(real, int) or real <= limit:
            return built, budget, real if isinstance(real, int) else None
        effective = budget if budget is not None else float("inf")
        if corpus_tokens:
            effective = min(effective, max(corpus_tokens, 1))
        if effective == float("inf"):
            effective = real
        budget = max(int(effective * limit / real * safety), min_budget)
        logger.info(
            "fit_by_count %s: counted %s > %s limit — rebuilding at "
            "budget=%s", model_id, real, limit, budget)
    if strict:
        raise PromptTooLongError(real, limit)
    logger.warning(
        "fit_by_count %s: still %s > %s limit after %s rounds — returning "
        "the last build", model_id, real, limit, max_rounds)
    return built, budget, real
