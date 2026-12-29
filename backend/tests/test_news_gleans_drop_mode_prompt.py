"""A News or World risks glean inside a Voice / Text mode thread runs
without the mode prompt (as the People glean does, test_read_turns).

The thread's agentic prompt node (prompt key voice / textmode) carries
the user's memory, scratchpad, recent context, raw recent entries, AI
preferences and artifacts index. A glean is a batch judgement against a
schema, so strip_agentic_prompts drops that node from what is sent, and
no tools go with it. The rest of the thread (the user's messages and the
earlier replies) stays in view, and the glean's own prompt still carries
the profile and the intentions.

Covers, for News (scoring first step, then step 2) and for World risks:
no marker of the mode prompt's placeholders in any request of either
step, no tools, the profile, the intentions and the thread's earlier
messages present, and (so the checks are not vacuous) the same thread's
ordinary reply does carry the memory marker and tools. Also
strip_agentic_prompts on a chain with both mode prompt nodes and a news
or World risks glean node.
"""
import json
from datetime import datetime, timedelta

import pytest  # noqa: F401

from backend.tests.test_news_glean_task import (  # noqa: F401 (fixtures)
    app, _llm_task_mod, generate_llm_response, _FakeSelf, _mk_user, _fresh,
    _news_prompt, _pending, _db,
)
from backend.tests.test_news_glean_scoring import (  # noqa: F401
    scoring, _ScoringProvider, _day,
)
from backend.tests.test_world_risks_glean import (  # noqa: F401
    wr, _item, _prompt as _world_risks_prompt,
)
from backend.tests.test_read_context import _prompt_node, _user_node
from backend.models import (
    Node, NodeContextArtifact, UserArtifact, UserProfile, UserRecentContext,
)
from backend.utils import news_glean, world_risks
from backend.utils.recent_entries import RAW_WINDOW_PIN
from backend.utils.session_helpers import (
    chain_has_agentic_prompt, strip_agentic_prompts,
)

MEMORY = "MEMORY-MARKER-4f1a"
SCRATCHPAD = "SCRATCHPAD-MARKER-77c2"
RECENT = "RECENT-CONTEXT-MARKER-92be"
RAW_RECENT = "RAW-RECENT-ENTRY-MARKER-0d35"
PROFILE = "PROFILE-MARKER-a6e8"
INTENTIONS = "INTENTIONS-MARKER-3b90"
EARLIER_USER = "THREAD-EARLIER-USER-MESSAGE-c1d7"
EARLIER_AI = "THREAD-EARLIER-AI-REPLY-58fa"
# Text of the voice prompt itself (prompts/voice.txt).
MODE_PROMPT_TEXT = "Loore is a personal AI platform"
MODE_MARKERS = (MEMORY, SCRATCHPAD, RECENT, RAW_RECENT)
THREAD_MARKERS = (PROFILE, INTENTIONS, EARLIER_USER, EARLIER_AI)


class _ToolsProvider(_ScoringProvider):
    """The scoring provider, also recording the tools of each call."""
    tools_seen = []

    @classmethod
    def reset(cls, *args, **kwargs):
        cls.tools_seen = []
        super().reset(*args, **kwargs)

    @classmethod
    def get_completion(cls, model_id, messages, api_keys, tools=None, **kw):
        with cls.lock:
            cls.tools_seen.append(tools)
        return super().get_completion(model_id, messages, api_keys,
                                      tools=tools, **kw)


def _seed_context(user):
    """The user's own text under every placeholder the mode prompt fills,
    plus the profile and intentions the glean prompts carry."""
    profile = UserProfile(user_id=user.id, generated_by="test",
                          tokens_used=1, ai_usage="chat")
    profile.set_content(f"Profile: {PROFILE}")
    _db.session.add(profile)
    _db.session.flush()
    for kind, text in (("memory", MEMORY), ("scratchpad", SCRATCHPAD),
                       ("intentions", INTENTIONS)):
        art = UserArtifact(user_id=user.id, kind=kind, title=kind.title(),
                           generated_by="test", ai_usage="chat")
        art.set_content(text)
        _db.session.add(art)
    recent = UserRecentContext(user_id=user.id, generated_by="test",
                               tokens_used=1, profile_id=profile.id,
                               ai_usage="chat")
    recent.set_content(RECENT)
    _db.session.add(recent)
    # A raw entry from before the thread started: the recent raw window.
    old = _user_node(user, None, f"An older entry. {RAW_RECENT}")
    old.created_at = datetime.utcnow() - timedelta(days=2)
    _db.session.flush()


def _voice_thread(user):
    """voice prompt -> user message -> AI reply; returns the AI reply. The
    prompt carries the raw window too, as in a thread that started before
    the memory was written (utils/recent_entries)."""
    llm_user = (_db.session.query(type(user)).filter_by(username="gpt-5")
                .first() or _mk_user("gpt-5", twitter_id="llm-gpt-5"))
    voice = _prompt_node(user, "voice")
    _db.session.add(NodeContextArtifact(
        node_id=voice.id, artifact_type=RAW_WINDOW_PIN, artifact_id=0))
    message = _user_node(user, voice.id, f"This morning: {EARLIER_USER}")
    reply = Node(user_id=llm_user.id, human_owner_id=user.id,
                 parent_id=message.id, node_type="llm", llm_model="gpt-5",
                 llm_task_status="completed", privacy_level="private",
                 ai_usage="chat")
    reply.set_content(f"I hear you. {EARLIER_AI}")
    _db.session.add(reply)
    _db.session.flush()
    return reply


def _all_text(call):
    return json.dumps(call["messages"], ensure_ascii=False)


def _generate(monkeypatch, user, prompt, reply):
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _ToolsProvider)
    generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                          user.id, source_mode=None)


def _assert_no_mode_prompt(calls):
    """Every request: none of the mode prompt's text or of the user's
    memory, scratchpad, recent context or raw recent entries, and no
    tools. Also the glean's own context and the thread are there."""
    assert len(_ToolsProvider.tools_seen) == len(calls)
    for call in calls:
        text = _all_text(call)
        for marker in MODE_MARKERS:
            assert marker not in text, marker
        assert MODE_PROMPT_TEXT not in text
        for marker in THREAD_MARKERS:
            assert marker in text, marker
    assert all(not t for t in _ToolsProvider.tools_seen), (
        _ToolsProvider.tools_seen)


def _ordinary_reply_holds_the_mode_prompt(monkeypatch, user, reply):
    """The same thread with a plain message instead of a glean: the mode
    prompt, every marker and the tools are sent."""
    question = _user_node(user, reply.id, "and what about the evening?")
    llm_reply = _pending(user, question)
    _ToolsProvider.reset({"verdict": "x", "picks": []})
    _generate(monkeypatch, user, question, llm_reply)
    call = _ToolsProvider.calls[-1]
    text = _all_text(call)
    for marker in MODE_MARKERS:
        assert marker in text, marker
    assert MODE_PROMPT_TEXT in text
    assert _ToolsProvider.tools_seen[-1], "no tools on the agentic turn"


def _split(calls):
    scoring_calls = [c for c in calls
                     if c["schema"] == news_glean.NEWS_SCORE_SCHEMA]
    step_two = [c for c in calls if c not in scoring_calls]
    # The scoring step ran (so its prefix was checked) and step 2 ran once.
    assert scoring_calls
    assert len(step_two) == 1
    return scoring_calls, step_two[0]


def test_news_glean_in_a_voice_thread_sends_no_mode_prompt(scoring, monkeypatch):  # noqa: F811
    boss = _mk_user("boss", approved=True, plan="alpha", is_admin=True)
    _db.session.flush()
    _seed_context(boss)
    earlier = _voice_thread(boss)
    _day()
    prompt = _news_prompt(boss, earlier.id)
    reply = _pending(boss, prompt)
    _ToolsProvider.reset({"verdict": "One today.", "picks": [
        {"n": 1, "qt": "For your plans.", "relevance": 70,
         "recommend": True}]})
    _generate(monkeypatch, boss, prompt, reply)

    node = _fresh(reply.id)
    assert node.llm_task_status == "completed", node.llm_task_error
    calls = list(_ToolsProvider.calls)
    _, step_two = _split(calls)
    assert "Answer with a verdict and a list of picks" in _all_text(step_two)
    _assert_no_mode_prompt(calls)
    _ordinary_reply_holds_the_mode_prompt(monkeypatch, boss, node)


def test_world_risks_glean_in_a_voice_thread_sends_no_mode_prompt(wr, monkeypatch):  # noqa: F811
    boss = _mk_user("boss", approved=True, plan="alpha", is_admin=True)
    _db.session.flush()
    _seed_context(boss)
    earlier = _voice_thread(boss)
    _item(1, "Battery supply chain disrupted", hours_ago=1)
    _item(2, "Unrelated sports doping case")
    _item(3, "Lab biosafety incident reported", hours_ago=3)
    prompt = _world_risks_prompt(boss, earlier.id)
    reply = _pending(boss, prompt)
    _ToolsProvider.reset({"verdict": "One today.", "picks": [
        {"n": 1, "qt": "For your plans.", "relevance": 70,
         "recommend": True}]})
    _generate(monkeypatch, boss, prompt, reply)

    node = _fresh(reply.id)
    assert node.llm_task_status == "completed", node.llm_task_error
    calls = list(_ToolsProvider.calls)
    _, step_two = _split(calls)
    assert step_two["schema"] == world_risks.FEED_SCHEMA
    _assert_no_mode_prompt(calls)
    _ordinary_reply_holds_the_mode_prompt(monkeypatch, boss, node)


@pytest.mark.parametrize("glean_key", ["read_news", "read_world_risks"])
def test_strip_drops_only_the_mode_prompt_nodes(app, glean_key):  # noqa: F811
    boss = _mk_user("boss", approved=True, plan="alpha", is_admin=True)
    _db.session.flush()
    voice = _prompt_node(boss, "voice")
    first = _user_node(boss, voice.id, "first message")
    textmode = _prompt_node(boss, "textmode", parent_id=first.id)
    reply = _user_node(boss, textmode.id, "second message")
    glean = _prompt_node(boss, glean_key, parent_id=reply.id)
    _db.session.commit()
    chain = [voice, first, textmode, reply, glean]

    stripped, dropped = strip_agentic_prompts(chain, keep=glean)

    assert dropped == [voice, textmode]
    assert stripped == [first, reply, glean]
    assert chain_has_agentic_prompt(chain)
    assert not chain_has_agentic_prompt(stripped)
