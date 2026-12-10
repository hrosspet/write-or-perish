"""With "External references" off, the AI neither reads nor writes the
Saved References Digest.

- The artifacts index in the session instructions lists the digest only
  while the switch is on, also when a render from before the switch is in
  the #192 render cache: the render variant carries the switch, so the
  next reply takes a fresh key. Turned on again, the digest is listed
  again. The digest itself is kept.
- read_artifact on it answers that External references are switched off,
  and a digest read in an earlier turn is not given again.
- update_artifact on it is refused the same way, names no version, and
  no answer to a write (in its turn or replayed later) shows its text.
- The index and the render key follow the user's switch alone, with the
  SEMANTIC_SEARCH_AGENTIC killswitch on or off.

The harness is test_retrieval_loop.py's (real generation loop, scripted
provider) with test_prewarm_wait.py's fake Redis, as in
test_artifact_deletion_prompt.py.
"""
from unittest.mock import MagicMock

import pytest

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _llm_task_mod, generate_llm_response, _FakeSelf, _build_chain,
    _mk_artifact, _resp, _ScriptedProvider,
)
from backend.tests.test_prewarm_wait import _FakeRedis
from backend.extensions import db as _db
from backend.models import Node, UserArtifact
from backend.utils.context_artifacts import sync_context_artifacts
from backend.utils.external_guidance import (
    REFERENCES_DIGEST_KIND, REFERENCES_DIGEST_OFF_ERROR,
)
import backend.utils.prompt_cache as prompt_cache

PROMPT = "You are Loore.\n\nArtifacts:\n{user_artifacts_index}"
DIGEST_TITLE = "Saved References Digest"


@pytest.fixture
def redis(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(prompt_cache, "_client", lambda config: fake)
    return fake


def _render_keys(redis):
    return sorted(k for k in redis.store
                  if k.startswith(prompt_cache._KEY_PREFIX))


def _session(source_mode):
    """An agentic session whose instructions carry the artifacts index,
    with a digest and a custom artifact pinned at its start."""
    alice, system, user_node, llm_node = _build_chain(source_mode)
    prompt = system.get_artifact("prompt")
    prompt.set_content(PROMPT)
    system.set_content(PROMPT)
    digest = _mk_artifact(alice.id, REFERENCES_DIGEST_KIND,
                          "# Topics\n- gardening", title=DIGEST_TITLE)
    _mk_artifact(alice.id, "reading-list", "1. Dune", title="Reading List")
    _db.session.flush()
    sync_context_artifacts(system.id, alice.id, PROMPT)
    _db.session.commit()
    return alice, system, user_node, llm_node, digest


def _system_text(call):
    texts = [m["text"] for m in call["messages"] if "Artifacts:" in m["text"]]
    assert len(texts) == 1, call["messages"]
    return texts[0]


def _turn(alice, parent, source_mode):
    """One reply under *parent*; returns the system text it sent."""
    user_node = Node(user_id=alice.id, human_owner_id=alice.id,
                     parent_id=parent.id, node_type="user",
                     privacy_level="private", ai_usage="chat")
    user_node.set_content("and now?")
    _db.session.add(user_node)
    _db.session.flush()
    llm_user = _db.session.query(type(alice)).filter_by(
        username="gpt-5").first()
    llm_node = Node(user_id=llm_user.id, human_owner_id=alice.id,
                    parent_id=user_node.id, node_type="llm",
                    llm_model="gpt-5", llm_task_status="pending",
                    privacy_level="private", ai_usage="chat")
    llm_node.set_content("[LLM response generation pending...]")
    _db.session.add(llm_node)
    _db.session.commit()
    _ScriptedProvider.reset([_resp("Noted.")])
    generate_llm_response(_FakeSelf(), user_node.id, llm_node.id, "gpt-5",
                          alice.id, source_mode=source_mode)
    return _system_text(_ScriptedProvider.calls[0]), llm_node


def _switch(alice, on):
    alice.external_content_enabled = on
    _db.session.commit()


@pytest.mark.parametrize("source_mode", ["textmode", "voice"])
def test_the_index_lists_the_digest_only_while_the_switch_is_on(
        app, redis, source_mode):  # noqa: F811
    alice, system, user_node, llm_node, digest = _session(source_mode)

    _ScriptedProvider.reset([_resp("Hello.")])
    generate_llm_response(_FakeSelf(), user_node.id, llm_node.id, "gpt-5",
                          alice.id, source_mode=source_mode)
    on = _system_text(_ScriptedProvider.calls[0])
    assert REFERENCES_DIGEST_KIND in on and DIGEST_TITLE in on
    assert "reading-list" in on
    assert len(_render_keys(redis)) == 1   # the render is cached

    _switch(alice, False)
    off, last = _turn(alice, llm_node, source_mode)
    assert REFERENCES_DIGEST_KIND not in off and DIGEST_TITLE not in off
    assert "reading-list" in off
    # A fresh key: the render with the digest is not served.
    assert len(_render_keys(redis)) == 2
    # The digest is kept.
    assert UserArtifact.query.get(digest.id).get_content() == (
        "# Topics\n- gardening")

    _switch(alice, True)
    again, _ = _turn(alice, last, source_mode)
    assert again == on
    assert len(_render_keys(redis)) == 2   # the first render, served again


def test_render_system_message_leaves_it_out(app):  # noqa: F811
    """render_system_message is the pre-warm's render (byte-identical to
    the reply's)."""
    alice, system, *_ = _session("voice")
    assert DIGEST_TITLE in _llm_task_mod.render_system_message(
        system, alice.id)
    _switch(alice, False)
    _db.session.expire_all()
    text = _llm_task_mod.render_system_message(
        Node.query.get(system.id), alice.id)
    assert DIGEST_TITLE not in text and REFERENCES_DIGEST_KIND not in text
    assert "reading-list" in text


@pytest.mark.parametrize("killswitch", [True, False])
def test_the_index_and_the_render_key_follow_the_switch(
        app, killswitch):  # noqa: F811
    """The index lists the digest by the user's switch alone, with the
    SEMANTIC_SEARCH_AGENTIC killswitch on or off, and the render variant
    (the render cache's key) differs between the two states of the switch
    in both, so no two renders that differ in this line share a key. With
    the killswitch on the keys are the ones they were (no `k` part)."""
    alice, *_ = _session("textmode")
    app.config["SEMANTIC_SEARCH_AGENTIC"] = killswitch
    try:
        seen = {}
        for on in (True, False):
            _switch(alice, on)
            variant = _llm_task_mod._render_variant(alice.id)
            *_, index = _llm_task_mod.get_user_artifacts_context(alice.id)
            assert (REFERENCES_DIGEST_KIND in index) is on
            assert "reading-list" in index
            assert (_read_digest(alice)["status"] == "success") is on
            if killswitch:
                assert not variant.endswith("k")
                assert ("e1" in variant) is on
            seen[on] = variant
        assert seen[True] != seen[False]
    finally:
        app.config["SEMANTIC_SEARCH_AGENTIC"] = True


def _read_digest(alice):
    llm_node = MagicMock()
    llm_node.llm_model = "gpt-5"
    return _llm_task_mod._execute_tool_calls(
        [{"name": "read_artifact", "input": {"kind": REFERENCES_DIGEST_KIND}}],
        llm_node, [], alice.id)[0]


def test_read_artifact_answers_that_references_are_switched_off(
        app):  # noqa: F811
    alice, *_ = _session("textmode")
    _switch(alice, False)
    result = _read_digest(alice)
    assert result["status"] == "error"
    assert result["error"] == REFERENCES_DIGEST_OFF_ERROR
    assert "artifact_id" not in result

    _switch(alice, True)
    result = _read_digest(alice)
    assert result["status"] == "success"
    assert result["kind"] == REFERENCES_DIGEST_KIND


def test_a_digest_read_earlier_is_not_given_again_while_off(
        app):  # noqa: F811
    alice, *_ = _session("textmode")
    read = _read_digest(alice)
    assert read["status"] == "success"
    text = _llm_task_mod._retrieval_injection_text(read, alice.id)
    assert "# Topics" in text

    _switch(alice, False)
    assert _llm_task_mod._retrieval_injection_text(read, alice.id) is None
    # Another artifact read the same way is given as before.
    llm_node = MagicMock()
    llm_node.llm_model = "gpt-5"
    other = _llm_task_mod._execute_tool_calls(
        [{"name": "read_artifact", "input": {"kind": "reading-list"}}],
        llm_node, [], alice.id)[0]
    assert "1. Dune" in _llm_task_mod._retrieval_injection_text(
        other, alice.id)

    _switch(alice, True)
    assert "# Topics" in _llm_task_mod._retrieval_injection_text(
        read, alice.id)


def _write_digest(alice, **inp):
    llm_node = MagicMock()
    llm_node.llm_model = "gpt-5"
    return _llm_task_mod._execute_tool_calls(
        [{"name": "update_artifact",
          "input": {"kind": REFERENCES_DIGEST_KIND, **inp}}],
        llm_node, [], alice.id)[0]


def _digest_versions(alice):
    return UserArtifact.query.filter_by(
        user_id=alice.id, kind=REFERENCES_DIGEST_KIND).count()


def test_update_artifact_is_refused_and_shows_no_text_while_off(
        app):  # noqa: F811
    """The live path: the write is refused before the digest is looked
    up, names no version, and the next round gets no current text."""
    alice, *_ = _session("textmode")
    _switch(alice, False)
    for inp in ({"updated_content": "x"},
                {"updated_content": "x", "base_version": 1}):
        result = _write_digest(alice, **inp)
        assert result["status"] == "error"
        assert result["error"] == REFERENCES_DIGEST_OFF_ERROR
        assert "current_artifact_id" not in result
        assert _llm_task_mod._artifact_current_text(result, alice.id) == (
            None, None)
        report = _llm_task_mod._artifact_write_report(
            result, alice.id, known=set())
        assert "# Topics" not in report
    assert _digest_versions(alice) == 1

    # On, the same call is judged as any other write.
    _switch(alice, True)
    result = _write_digest(alice, updated_content="x")
    assert result["status"] == "error"
    assert result["current_artifact_id"]
    text, _row = _llm_task_mod._artifact_current_text(result, alice.id)
    assert "# Topics" in text


def test_a_refusal_from_before_the_switch_replays_no_text(
        app):  # noqa: F811
    """The replay path, refusal: a write refused while the switch was on
    named the digest's current version; with the switch off neither the
    next round nor a later turn's replay shows its text."""
    alice, *_ = _session("textmode")
    refused = _write_digest(alice, updated_content="x")   # no base_version
    assert refused["current_artifact_id"]
    assert "# Topics" in _llm_task_mod._artifact_write_report(
        refused, alice.id, known=set())

    _switch(alice, False)
    assert _llm_task_mod._artifact_current_text(refused, alice.id) == (
        None, None)
    replay = _llm_task_mod._artifact_write_report(
        refused, alice.id, known=set())
    assert "# Topics" not in replay
    assert replay.startswith("update_artifact failed")


def test_a_write_from_before_the_switch_replays_no_text(app):  # noqa: F811
    """The replay path, a saved write: its answer shows the digest's new
    text or a diff while the switch is on, and neither while it is off."""
    alice, *_ = _session("textmode")
    saved = _write_digest(alice, base_version=1,
                          updated_content="# Topics\n- gardening\n- tea")
    assert saved["status"] == "success"
    assert "tea" in _llm_task_mod._artifact_write_report(saved, alice.id)

    _switch(alice, False)
    for known in (None, set()):
        report = _llm_task_mod._artifact_write_report(
            saved, alice.id, known=known)
        assert "tea" not in report and "gardening" not in report
        assert "External references are switched off" in report

    _switch(alice, True)
    assert "tea" in _llm_task_mod._artifact_write_report(
        saved, alice.id, known=set())


def test_the_kind_is_the_digest_tasks_own():
    """The task module is not imported here (its celery glue); its
    constant is read from the source."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1]
           / "tasks" / "external_digest.py").read_text()
    assert f'DIGEST_KIND = "{REFERENCES_DIGEST_KIND}"' in src
