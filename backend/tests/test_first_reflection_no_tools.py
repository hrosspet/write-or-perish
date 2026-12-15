"""The first letters' first reflection runs without tools (Peter,
2026-12-07; utils/first_reflection.py): a thread under the
cohort_first_reflection prompt gets no tool on any turn, in Voice and in
Text, is told which mode the person is in, is cached like an agentic
thread on Anthropic, and its voice pre-warm is sent without tools, as its
replies are. A Voice or Text thread keeps its tools.

The real generate_llm_response against the scripted provider of
test_retrieval_loop (no model is called).
"""
import pytest

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    _FakeSelf, _ScriptedProvider, _build_chain, _db, _llm_task_mod, _resp,
    app, generate_llm_response,
)
from backend.models import UserPrompt


def _reflection_chain(prompt_key="cohort_first_reflection",
                      source_mode="voice"):
    alice, system, user_node, llm_node = _build_chain(source_mode)
    prompt = UserPrompt.query.get(system.get_artifact("prompt").id)
    prompt.prompt_key = prompt_key
    system.prompt_key = prompt_key
    _db.session.commit()
    return alice, system, user_node, llm_node


def _reply(alice, user_node, llm_node, source_mode):
    _ScriptedProvider.reset([_resp("A plain answer.")])
    generate_llm_response(_FakeSelf(), user_node.id, llm_node.id, "gpt-5",
                          alice.id, source_mode=source_mode)
    return _ScriptedProvider.calls[-1]


@pytest.mark.parametrize("source_mode, note", [
    ("voice", "[Mode: Voice. The person is speaking and hears your reply "
              "aloud.]"),
    ("textmode", "[Mode: Text. The person is typing and reads your reply.]"),
])
def test_a_reply_in_the_reflection_has_no_tools(app, source_mode, note):
    alice, _system, user_node, llm_node = _reflection_chain(
        source_mode=source_mode)
    call = _reply(alice, user_node, llm_node, source_mode)
    assert call["tools"] is None
    last = call["messages"][-1]
    assert last["role"] == "user" and last["text"].endswith(note)
    # Not the agentic mode notes, which ask for markdown in text.
    assert "Use formatting" not in last["text"]


def test_a_voice_thread_keeps_its_tools(app):
    alice, _system, user_node, llm_node = _build_chain("voice")
    call = _reply(alice, user_node, llm_node, "voice")
    assert call["tools"]
    assert "[Mode: Voice. The person is speaking" not in "".join(
        m["text"] for m in call["messages"])


def test_the_reflection_is_cached_and_warmed_without_tools(app, monkeypatch):
    """On Anthropic the reflection's prompt and conversation carry cache
    breakpoints like an agentic thread's, and the voice pre-warm sends no
    tools, so the reply reads the warm."""
    import backend.utils.prompt_cache as prompt_cache
    from backend.tests.test_training_key_own_rows import _FakeRedis
    monkeypatch.setattr(prompt_cache, "_client", lambda config: _FakeRedis())
    monkeypatch.setitem(app.config, "SUPPORTED_MODELS", {
        **app.config["SUPPORTED_MODELS"],
        "claude-test": {"provider": "anthropic", "api_model": "claude-x"},
    })
    warmed = []

    def _call_anthropic(api_model, messages, api_key, **kw):
        warmed.append(kw)
        return {"content": "", "input_tokens": 1, "output_tokens": 1,
                "total_tokens": 2}
    monkeypatch.setattr(_ScriptedProvider, "_call_anthropic",
                        staticmethod(_call_anthropic), raising=False)
    alice, system, user_node, llm_node = _reflection_chain()
    result = _llm_task_mod.prewarm_anthropic_cache(system.id, alice.id,
                                                   "claude-test")
    assert result["status"] == "ok", result
    assert warmed[-1]["tools"] is None
    _ScriptedProvider.reset([_resp("A plain answer.")])
    generate_llm_response(_FakeSelf(), user_node.id, llm_node.id,
                          "claude-test", alice.id, source_mode="voice")
    call = _ScriptedProvider.calls[-1]
    assert call["tools"] is None
    marked = [m for m in call["raw"] if isinstance(m["content"], list)
              and m["content"][-1].get("cache_control")]
    assert marked, "the reflection's prompt carries a cache breakpoint"


def test_the_first_reflections_limit_is_the_turns_last_note(
        app, monkeypatch):
    """Before the person starts their free period (#849), the reply in the
    first reflection is told how many turns are left, or to close it: in
    the turn's own notes after the mode, never in the system prompt or
    the conversation before them, which stay byte for byte the same."""
    from backend.utils import free_period
    asked = []

    def note(owner_id, parent_id):
        asked.append((owner_id, parent_id))
        return "[LIMIT NOTE]"
    monkeypatch.setattr(free_period, "reflection_note", note)
    alice, _system, user_node, llm_node = _reflection_chain(
        source_mode="voice")
    call = _reply(alice, user_node, llm_node, "voice")
    last = call["messages"][-1]
    assert last["text"].endswith(
        "[Mode: Voice. The person is speaking and hears your reply "
        "aloud.]\n[LIMIT NOTE]")
    assert "[LIMIT NOTE]" not in "".join(
        m["text"] for m in call["messages"][:-1])
    assert asked == [(alice.id, user_node.id)]


def test_a_reflection_reply_before_the_start_keeps_its_room_to_think(
        app, monkeypatch):
    """Before the start (any source), a reply in the first reflection
    asks for the output ceiling of the length cap: the model's room to
    think plus the visible reply (28,000 + 4,000 by default, the 32,000
    every reply has today), so it never thinks less than before."""
    from backend.utils import free_period
    asked = []

    def caps(owner_id, parent_id):
        asked.append((owner_id, parent_id))
        return free_period.caps_config()
    monkeypatch.setattr(free_period, "reflection_caps", caps)
    alice, _system, user_node, llm_node = _reflection_chain(
        source_mode="textmode")
    call = _reply(alice, user_node, llm_node, "textmode")
    assert call["max_tokens"] == 32_000
    assert asked == [(alice.id, user_node.id)]


def test_a_long_reflection_reply_ends_at_a_sentence(app, monkeypatch):
    """A reply longer than its visible length is kept up to its last
    complete sentence within it, completed, with no error."""
    from backend.models import Node
    from backend.utils import free_period
    monkeypatch.setattr(free_period, "reflection_caps",
                        lambda *a: free_period.ReflectionCaps(60_000, 10,
                                                              28_000))
    alice, _system, user_node, llm_node = _reflection_chain(
        source_mode="textmode")
    _ScriptedProvider.reset([_resp(
        "Thank you for telling me. That move sounds like it mattered a "
        "great deal, and I would like to hear more about it")])
    generate_llm_response(_FakeSelf(), user_node.id, llm_node.id, "gpt-5",
                          alice.id, source_mode="textmode")
    _db.session.expire_all()
    node = _db.session.get(Node, llm_node.id)
    assert node.llm_task_status == "completed"
    assert node.get_content() == "Thank you for telling me."


def test_a_reflection_reply_without_caps_asks_for_the_default(
        app, monkeypatch):
    from backend.utils import free_period
    monkeypatch.setattr(free_period, "reflection_caps", lambda *a: None)
    alice, _system, user_node, llm_node = _reflection_chain(
        source_mode="textmode")
    assert _reply(alice, user_node, llm_node, "textmode")["max_tokens"] is None


def test_a_thread_with_tools_is_never_asked_for_the_caps(app, monkeypatch):
    from backend.utils import free_period
    asked = []
    monkeypatch.setattr(free_period, "reflection_caps",
                        lambda *a: asked.append(a) or free_period.caps_config())
    alice, _system, user_node, llm_node = _build_chain("voice")
    call = _reply(alice, user_node, llm_node, "voice")
    assert asked == []
    assert call["max_tokens"] is None


def test_a_thread_with_tools_is_never_asked_for_the_limit(app, monkeypatch):
    from backend.utils import free_period
    asked = []
    monkeypatch.setattr(free_period, "reflection_note",
                        lambda *a: asked.append(a) or "[LIMIT NOTE]")
    alice, _system, user_node, llm_node = _build_chain("voice")
    call = _reply(alice, user_node, llm_node, "voice")
    assert asked == []
    assert "[LIMIT NOTE]" not in "".join(m["text"] for m in call["messages"])
