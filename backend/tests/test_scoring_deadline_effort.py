"""The news glean's scoring calls: a deadline for the whole call, and the
model's lowest effort.

- With a deadline, a stream that stalls or runs on is not retried once
  the deadline has passed (the retry waits are counted), and a stream
  still sending events stops at its first event after it. Without one,
  nothing changes.
- An effort goes to Anthropic as output_config.effort (beside the
  structured output's format) and to OpenAI as reasoning.effort.
- score_articles waits for no batch past its deadline, the first batch
  included (it runs on a worker like the others).
"""
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from backend.tests.test_one_shot_prompt_cache import (  # noqa: F401
    app, _fake_anthropic, _fake_openai, _plain, _CompletedStream,
)
from backend.utils import news_glean

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}},
          "required": ["x"], "additionalProperties": False}
ONE = [{"role": "user", "content": [{"type": "text", "text": "Score."}]}]


# ── Effort ─────────────────────────────────────────────────────────────

def test_anthropic_gets_the_effort_beside_the_format(app):  # noqa: F811
    providers, _ = _fake_openai()
    calls = _fake_anthropic(providers)
    providers.LLMProvider.get_completion(
        "claude-opus-5.5", ONE, {"anthropic": "k"}, max_tokens=2000,
        output_schema=SCHEMA, effort="low")
    assert _plain(calls[0])["output_config"] == {
        "format": {"type": "json_schema", "schema": SCHEMA},
        "effort": "low"}


def test_openai_gets_the_effort_as_reasoning_effort(app):  # noqa: F811
    providers, calls = _fake_openai()
    providers.LLMProvider.get_completion(
        "gpt-5.6-luna", ONE, {"openai": "k"}, user_id=7, effort="low")
    assert calls[0]["reasoning"] == {"effort": "low"}


def test_no_effort_no_field(app):  # noqa: F811
    providers, calls = _fake_openai()
    anthropic_calls = _fake_anthropic(providers)
    providers.LLMProvider.get_completion(
        "gpt-5.6-luna", ONE, {"openai": "k"}, user_id=7)
    providers.LLMProvider.get_completion(
        "claude-opus-5.5", ONE, {"anthropic": "k"}, max_tokens=900)
    assert "reasoning" not in calls[0]
    assert "output_config" not in anthropic_calls[0]


def test_the_scoring_models_name_their_lowest_effort():
    from backend.config import Config
    models = Config.SUPPORTED_MODELS
    for name in ("gpt-5.6-luna", "claude-sonnet-5.5", "claude-haiku-5.5",
                 "claude-opus-5.5"):
        assert models[name]["lowest_effort"] == "low", name


def test_a_thinking_model_gets_room_in_its_cap():
    assert news_glean.score_output_cap(25, 80) == 2_200
    assert news_glean.score_output_cap(25, 80, 4_000) == 6_200


def test_the_spend_estimate_counts_the_whole_cap(app):  # noqa: F811
    app.config["SUPPORTED_MODELS"] = {"m": {
        "provider": "openai", "api_model": "m",
        "input_price_per_mtok": 0.0, "output_price_per_mtok": 1.0}}
    # 2 batches over 30 articles: 30*80 + 2*(200+4000) output tokens.
    usd = news_glean.estimate_scoring_usd("m", 0, 0, 2, 30, per_article=80,
                                          thinking=4_000)
    assert usd == pytest.approx((30 * 80 + 2 * 4_200) / 1e6)


# ── The deadline, in the provider ──────────────────────────────────────

class _SlowStream:
    """A Responses stream that sends an event every *every* seconds and
    never finishes."""

    def __init__(self, every):
        self.every = every
        self.sent = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        while True:
            time.sleep(self.every)
            self.sent += 1
            yield SimpleNamespace(type="response.in_progress")


def _openai_with(stream_factory):
    providers, calls = _fake_openai()

    class Client:
        def __init__(self, api_key=None, **kwargs):
            self.responses = self

        def create(self, **kwargs):
            calls.append(kwargs)
            return stream_factory()

    providers.OpenAI = Client
    return providers, calls


def test_a_stream_still_running_stops_at_its_deadline(app):  # noqa: F811
    stream = _SlowStream(0.05)
    providers, calls = _openai_with(lambda: stream)
    with pytest.raises(providers.CallDeadlinePassed):
        providers.LLMProvider.get_completion(
            "gpt-5.6-luna", ONE, {"openai": "k"}, user_id=7,
            deadline=time.monotonic() + 0.3)
    # An event takes at least 0.05 s, so 0.3 s hold six at most, on a slow
    # machine fewer; the next one ends it.
    assert stream.sent <= 7
    assert len(calls) == 1


def test_no_retry_once_the_deadline_has_passed(app, monkeypatch):  # noqa: F811
    """A stall ends in a read error; with the deadline in less than the
    first retry wait (2 s) it is not sent again, nor waited for."""

    class Stalled:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def __iter__(self):
            raise httpx.ReadTimeout("stalled")
            yield  # pragma: no cover

    providers, calls = _openai_with(Stalled)
    waits = []
    monkeypatch.setattr(providers.time, "sleep", waits.append)
    with pytest.raises(providers.ProviderUnavailableError):
        providers.LLMProvider.get_completion(
            "gpt-5.6-luna", ONE, {"openai": "k"}, user_id=7,
            deadline=time.monotonic() + 1.0)
    assert waits == []
    assert len(calls) == 1


def test_without_a_deadline_a_stall_is_retried_as_before(app, monkeypatch):  # noqa: F811
    providers, calls = _openai_with(lambda: (_ for _ in ()).throw(
        httpx.ReadTimeout("stalled")))
    monkeypatch.setattr(providers, "STREAM_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(providers.time, "sleep", lambda s: None)
    with pytest.raises(providers.ProviderUnavailableError):
        providers.LLMProvider.get_completion(
            "gpt-5.6-luna", ONE, {"openai": "k"}, user_id=7)
    assert len(calls) == 3


def test_an_answer_within_the_deadline_is_unchanged(app):  # noqa: F811
    usage = SimpleNamespace(input_tokens=10, output_tokens=2,
                            total_tokens=12, input_tokens_details=None)
    response = SimpleNamespace(id="r", output=[], usage=usage,
                               status="completed", incomplete_details=None)
    providers, calls = _openai_with(lambda: _CompletedStream(response))
    out = providers.LLMProvider.get_completion(
        "gpt-5.6-luna", ONE, {"openai": "k"}, user_id=7,
        deadline=time.monotonic() + 5)
    assert out["input_tokens"] == 10 and len(calls) == 1


# ── The deadline, in score_articles ────────────────────────────────────

def _refs(n):
    return {i: {"item_id": i, "external_id": f"{i:064x}", "feed_key": "f",
                "feed_title": "F", "title": f"Story {i}", "url": "u",
                "summary": "s", "published_at": None}
            for i in range(1, n + 1)}


def test_a_stalled_first_batch_does_not_hold_the_step():
    """The first batch runs on a worker too: the step returns at its
    deadline, the stalled batch counted as failed and its articles left
    unscored (listable)."""
    over, ended = threading.Event(), []

    def call(msgs, seconds_left, cap):
        over.wait(30)
        ended.append(cap)
        raise RuntimeError("never answered in time")

    try:
        scores, responses, failed, unscored, _ = news_glean.score_articles(
            [{"role": "user", "content": [{"type": "text", "text": "P"}]}],
            _refs(3), call, batch_size=2, deadline=0.5)
        assert ended == []      # Back while the first call still stalls.
    finally:
        over.set()
    assert failed == 2 and sorted(unscored) == [1, 2, 3]
    assert responses == []


def test_every_call_gets_the_cap_with_room_to_think():
    caps = []

    def call(msgs, seconds_left, cap):
        caps.append(cap)
        return {"content": '{"scores": []}'}

    news_glean.score_articles(
        [{"role": "user", "content": [{"type": "text", "text": "P"}]}],
        _refs(3), call, batch_size=2, deadline=5, per_article=80,
        thinking=4_000)
    assert sorted(caps) == [4_280, 4_360]
