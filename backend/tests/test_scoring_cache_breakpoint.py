"""The news glean's scoring calls ask OpenAI to cache their shared prefix.

On GPT-5.6 and later OpenAI writes the prompt cache at a breakpoint; by
default (implicit mode) that is the end of the last user message, which
for a scoring call is its own batch, so no call read what another wrote.
A request with ``explicit_cache=True`` goes in explicit mode, and the
text block marked with CACHE_BREAKPOINT_KEY carries
``prompt_cache_breakpoint`` on its input_text part: the prefix is written
once and read by the next calls. A model that does not take the option,
and Anthropic, never get the marker or the option.
"""
from backend.tests.test_one_shot_prompt_cache import (  # noqa: F401
    app, _fake_anthropic, _fake_openai, _plain,
)

MARK = {"mode": "explicit"}
PREFIX = [
    {"role": "system", "content": [{"type": "text", "text": "System."}]},
    {"role": "user", "content": [
        {"type": "text", "text": "Profile and list stub.",
         "prompt_cache_breakpoint": MARK}]},
]
CALL = PREFIX + [
    {"role": "user", "content": [{"type": "text", "text": "Batch 1."}]}]


def test_explicit_cache_sends_the_breakpoint_and_the_mode(app):
    providers, calls = _fake_openai()
    providers.LLMProvider.get_completion(
        "gpt-5.6-luna", CALL, {"openai": "k"}, user_id=7,
        explicit_cache=True)
    sent = _plain(calls[0])
    assert sent["extra_body"] == {"prompt_cache_options": MARK}
    assert sent["input"][1] == {"role": "user", "content": [
        {"type": "input_text", "text": "Profile and list stub.",
         "prompt_cache_breakpoint": MARK}]}
    # The batch after the breakpoint carries none.
    assert sent["input"][2] == {"role": "user", "content": [
        {"type": "input_text", "text": "Batch 1."}]}


def test_without_explicit_cache_the_marker_is_dropped(app):
    providers, calls = _fake_openai()
    providers.LLMProvider.get_completion(
        "gpt-5.6-luna", CALL, {"openai": "k"}, user_id=7)
    sent = _plain(calls[0])
    assert "extra_body" not in sent
    assert "prompt_cache_breakpoint" not in str(sent["input"])


def test_an_older_openai_model_gets_neither(app):
    providers, calls = _fake_openai()
    providers.LLMProvider.get_completion(
        "gpt-5.5", CALL, {"openai": "k"}, user_id=7, explicit_cache=True)
    sent = _plain(calls[0])
    assert "extra_body" not in sent
    assert "prompt_cache_breakpoint" not in str(sent["input"])


def test_anthropic_never_gets_the_marker(app):
    providers, _ = _fake_openai()
    calls = _fake_anthropic(providers)
    providers.LLMProvider.get_completion(
        "claude-opus-5.5", CALL, {"anthropic": "k"}, max_tokens=900,
        explicit_cache=True)
    assert "prompt_cache_breakpoint" not in str(_plain(calls[0]))


def test_the_callers_messages_are_not_changed(app):
    providers, _ = _fake_openai()
    before = _plain(CALL)
    providers.LLMProvider.get_completion(
        "gpt-5.5", CALL, {"openai": "k"}, user_id=7)
    assert _plain(CALL) == before
