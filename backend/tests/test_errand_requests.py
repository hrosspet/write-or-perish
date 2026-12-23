"""The requests of the one who goes (utils/web_requests.py, A.240): what
they carry, word for word, and what comes back of both providers' streams,
also of one that breaks off. A server on 127.0.0.1 plays the providers."""
import json
import time

import pytest

from backend.tests.fake_web_provider import FakeProvider
from backend.tests.test_sign_in_links import (  # noqa: F401
    real_app, _db, User)
from backend.utils import errand_pdf
from backend.utils import web_requests as wr

LAW = "https://law.example/31a"
GUIDE = "https://guide.example/clubs"
PAGE = "Who works without pay is liable only for intent."
NOTE = "What would one person be liable for who signs?"
SYSTEM = "You are doing an errand for somebody."
CLAUDE, GPT = "claude-opus-5.6", "gpt-6.3-astra"

ROUND = [("say", "The rule on people who work without pay"),
         ("search", "liability volunteers", [(LAW, "31a"), (GUIDE, "")]),
         ("say", "The text of the rule itself"),
         ("page", LAW, "Section 31a", PAGE)]


@pytest.fixture
def app(real_app):  # noqa: F811
    with real_app.app_context():
        yield real_app


@pytest.fixture
def play(monkeypatch):
    fakes = []

    def start(*plays):
        fake = FakeProvider(
            plays[0] if len(plays) == 1 and callable(plays[0])
            else plays).start()
        for name, value in fake.environment.items():
            monkeypatch.setenv(name, value)
        fakes.append(fake)
        return fake
    yield start
    for fake in fakes:
        fake.stop()


def ask(model, turns=None, **kw):
    return wr.ask(model, SYSTEM, turns or [{"by": "us", "text": NOTE}],
                  {"anthropic": "k-a", "openai": "k-o"},
                  **{"user_id": 7, "searches": 12, "pages": 20,
                     "page_tokens": 20000, **kw})


def test_the_whole_anthropic_request_is_the_prompt_the_note_and_the_tools(
        app, play):
    fake = play([("say", "I have what I need.")])
    ask(CLAUDE)
    assert fake.requests[0]["body"] == {
        "model": "claude-opus-5-6", "max_tokens": 32000, "stream": True,
        "system": [{"type": "text", "text": SYSTEM}],
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": NOTE,
             "cache_control": {"type": "ephemeral"}}]}],
        "tools": [
            {"type": "web_search_20250305", "name": "web_search",
             "max_uses": 12},
            {"type": "web_fetch_20250910", "name": "web_fetch",
             "max_uses": 20, "max_content_tokens": 20000},
            errand_pdf.TOOL]}


def test_the_whole_openai_request_adds_only_the_keyed_hash(app, play):
    from backend.utils.safety_identifier import openai_safety_identifier
    fake = play([("say", "Done.")])
    ask(GPT)
    assert fake.requests[0]["body"] == {
        "model": "gpt-6.3-astra", "instructions": SYSTEM,
        "input": [{"role": "user", "content": NOTE}],
        "max_output_tokens": 32000, "store": False, "stream": True,
        "safety_identifier": openai_safety_identifier(7),
        "tools": [{"type": "web_search"}], "max_tool_calls": 32,
        "include": ["web_search_call.action.sources"]}


@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_the_headers_name_nobody(app, play, model):
    fake = play([("say", "Done.")])
    ask(model)
    known = {"host", "accept", "accept-encoding", "connection", "user-agent",
             "content-type", "content-length", "x-api-key", "authorization",
             "anthropic-version", "anthropic-beta", "async-encoding",
             "idempotency-key"}
    for name in fake.requests[0]["headers"]:
        assert name.lower() in known or name.lower().startswith(
            "x-stainless-"), name


@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_steps_sources_and_counts(app, play, model):
    play(ROUND + [("say", "I have what I need.")])
    steps = []
    answer = ask(model, on_step=lambda step, so_far: steps.append(step))
    assert [(s.kind, s.line, s.words, s.url) for s in steps] == [
        ("search", "The rule on people who work without pay",
         "liability volunteers", ""),
        ("page", "The text of the rule itself", "", LAW)]
    assert (answer.ended, answer.searches, answer.pages) == ("done", 1, 1)
    assert set(answer.sources) == {LAW, GUIDE}
    assert answer.text == "I have what I need."
    fields = wr.cost_fields(model, answer)
    assert fields["input_tokens"] == 5000
    price = app.config["SUPPORTED_MODELS"][model]
    assert fields["cost_microdollars"] == (
        5000 * price["input_price_per_mtok"]
        + 200 * price["output_price_per_mtok"] + 10_000)


def test_a_pause_goes_on_with_everything_unchanged(app, play):
    fake = play([("think", "hm")] + ROUND + [("pause",)],
                [("say", "I have what I need.")])
    first = ask(CLAUDE)
    assert first.ended == "paused"
    ask(CLAUDE, [{"by": "us", "text": NOTE},
                 {"by": "model", "blocks": first.blocks}])
    before, after = (r["body"] for r in fake.requests)
    assert after["tools"] == before["tools"]
    assert after["messages"][0] == before["messages"][0]
    sent = after["messages"][1]
    assert sent["role"] == "assistant"
    assert [b["type"] for b in sent["content"]] == [
        "thinking", "text", "server_tool_use", "web_search_tool_result",
        "text", "server_tool_use", "web_fetch_tool_result"]
    assert sent["content"][0] == {"type": "thinking", "thinking": "hm",
                                  "signature": "sig"}
    assert sent["content"][2]["input"] == {"query": "liability volunteers"}
    assert set(sent["content"][2]) == {"type", "id", "name", "input"}
    assert sent["content"][3]["content"][0]["encrypted_content"] == "sealed=="


def test_a_broken_stream_is_not_sent_again_and_keeps_what_came(app, play):
    fake = play(ROUND + [("break",)])
    answer = ask(CLAUDE)
    assert answer.ended == "broken" and len(fake.requests) == 1
    assert (answer.searches, answer.pages) == (1, 1)
    assert not answer.counted and answer.usage["input_tokens"] >= 100
    assert answer.called == {"search": 1, "page": 1}
    assert [b["type"] for b in wr.without_loose_end(answer.blocks)][-1] == \
        "web_fetch_tool_result"


def test_a_broken_openai_stream(app, play):
    fake = play(ROUND + [("break",)])
    answer = ask(GPT)
    assert answer.ended == "broken" and len(fake.requests) == 1
    assert (answer.searches, answer.pages) == (1, 1)
    assert LAW in answer.sources and answer.sent > 0
    assert answer.called == {"search": 1, "page": 1}


def test_a_page_that_never_came_is_left_out_before_a_new_message(app, play):
    play(ROUND + [("think", "next"), ("loose", GUIDE), ("pause",)])
    kept = wr.without_loose_end(ask(CLAUDE).blocks)
    assert kept[-1]["type"] == "web_fetch_tool_result"


@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_stop_ends_the_stream(app, play, monkeypatch, model):
    monkeypatch.setattr(wr, "STOP_CHECK_SECONDS", 0)
    fake = play(ROUND + [("wait", 0.3)] + ROUND * 3)
    steps = []
    answer = ask(model, on_step=lambda step, so_far: steps.append(step),
                 should_stop=lambda: len(steps) == 2)
    assert answer.ended == "stopped" and len(steps) == 2
    assert answer.searches == 1 and not answer.counted
    assert len(fake.requests) == 1


def test_the_deadline_ends_the_stream(app, play):
    play(ROUND + [("wait", 0.2)] + ROUND)
    assert ask(CLAUDE, deadline=time.monotonic() + 0.1).ended == "late"


@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_a_refusal_and_a_cut_answer(app, play, model):
    play([("refuse", "no")] if model == GPT else [("refuse",)],
         [("say", "Half"), ("cut",)])
    assert ask(model).ended == "refused"
    assert ask(model).ended == "cut"


def test_at_the_limit(app, play):
    play([("search", "one", [(LAW, "")]), ("search", "two", "limit"),
          ("say", "I have what I need.")])
    answer = ask(CLAUDE)
    assert answer.at_limit and answer.searches == 1


def test_a_provider_that_is_down_counts_as_broken(app, play, monkeypatch):
    fake = play(lambda request: 529)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    answer = ask(CLAUDE)
    assert answer.ended == "broken" and not answer.blocks
    assert len(fake.requests) == 3      # the SDK's own, before any search


def test_writing_without_tools(app, play):
    fake = play([("say", "{}")], [("say", "{}")])
    turns = [{"by": "us", "text": NOTE},
             {"by": "model", "blocks": [{"type": "text", "text": "So."}]},
             {"by": "us", "text": "Write."}]
    ask(CLAUDE, turns, no_tools=True)
    ask(GPT, turns, no_tools=True)
    claude, gpt = (r["body"] for r in fake.requests)
    assert claude["tool_choice"] == {"type": "none"} and claude["tools"]
    assert "tools" not in gpt and "max_tool_calls" not in gpt
    assert gpt["input"][1] == {"role": "assistant", "content": "So."}


def test_a_model_without_search(app):
    assert wr.can_search(CLAUDE) and wr.can_search(GPT)
    assert not wr.can_search("claude-opus-3")


def test_nothing_of_the_note_is_logged(app, play, caplog):
    caplog.set_level("DEBUG")
    play(ROUND + [("break",)])
    ask(CLAUDE)
    ours = [r for r in caplog.records if r.name.startswith("backend")]
    text = json.dumps([r.getMessage() for r in ours])
    for word in ("liable", "liability volunteers", "law.example"):
        assert word not in text


@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_a_step_too_many_ends_the_stream(app, play, model):
    play(ROUND * 3)
    steps = []

    def on_step(step, so_far):
        steps.append(step)
        return len(steps) > 2
    answer = ask(model, on_step=on_step)
    assert answer.ended == "limit" and len(steps) == 3
    if model == CLAUDE:
        kept = wr.without_loose_end(answer.blocks)
        assert [b["type"] for b in kept if "tool" in b["type"]] == [
            "server_tool_use", "web_search_tool_result",
            "server_tool_use", "web_fetch_tool_result"]


def test_a_request_never_begun_costs_nothing(app, play, monkeypatch):
    play(lambda request: 500)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    answer = ask(GPT)
    assert answer.ended == "broken" and not answer.started
    assert wr.cost_fields(GPT, answer)["cost_microdollars"] == 0
