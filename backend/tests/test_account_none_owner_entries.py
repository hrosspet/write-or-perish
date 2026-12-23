"""The account's None also holds for its entries when someone else asks in
the same thread (Peter, 2026-12-14: "account ai usage None means no AI
requests go out").

Person A (account None) wrote an entry marked Chat in a public thread;
person B (account Chat) writes under it and asks for a reply. A's entry is
left out of what reaches the model, B's own entry is sent; asking on A's
entry itself is refused. With A's account at Chat both are sent, as
before.

Runs the real task body through the test_retrieval_loop harness; nothing
reaches a real model.
"""
from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _llm_task_mod, generate_llm_response, _FakeSelf,
    _ScriptedProvider, _resp, _mk_user,
)
from backend.extensions import db as _db
from backend.models import Node


def _thread(a_account):
    anna = _mk_user("anna", approved=True, plan="alpha",
                    default_ai_usage=a_account)
    ben = _mk_user("ben", approved=True, plan="alpha",
                   default_ai_usage="chat")
    llm = _mk_user("gpt-5", twitter_id="llm-gpt-5")
    root = Node(user_id=anna.id, human_owner_id=anna.id, node_type="user",
                privacy_level="public", ai_usage="chat")
    root.set_content("ANNA'S PUBLIC ENTRY")
    _db.session.add(root)
    _db.session.flush()
    mine = Node(user_id=ben.id, human_owner_id=ben.id, parent_id=root.id,
                node_type="user", privacy_level="public", ai_usage="chat")
    mine.set_content("BEN'S REPLY BELOW IT")
    _db.session.add(mine)
    _db.session.flush()
    placeholder = Node(user_id=llm.id, human_owner_id=ben.id,
                       parent_id=mine.id, node_type="llm", llm_model="gpt-5",
                       llm_task_status="pending", privacy_level="private",
                       ai_usage="chat")
    placeholder.set_content("[LLM response generation pending...]")
    _db.session.add(placeholder)
    _db.session.commit()
    return anna, ben, root, mine, placeholder


def _sent():
    return "\n".join(m["text"] for call in _ScriptedProvider.calls
                     for m in call["messages"])


def test_an_entry_of_an_account_set_to_none_is_left_out(app):  # noqa: F811
    _anna, ben, _root, mine, placeholder = _thread("none")
    _ScriptedProvider.reset([_resp("A reply to Ben.")])
    generate_llm_response(_FakeSelf(), mine.id, placeholder.id, "gpt-5",
                          ben.id)
    assert _ScriptedProvider.calls, "Ben's own request goes out"
    assert "BEN'S REPLY BELOW IT" in _sent()
    assert "ANNA'S PUBLIC ENTRY" not in _sent()


def test_with_that_account_at_chat_it_is_sent_as_before(app):  # noqa: F811
    _anna, ben, _root, mine, placeholder = _thread("chat")
    _ScriptedProvider.reset([_resp("A reply to Ben.")])
    generate_llm_response(_FakeSelf(), mine.id, placeholder.id, "gpt-5",
                          ben.id)
    assert "BEN'S REPLY BELOW IT" in _sent()
    assert "ANNA'S PUBLIC ENTRY" in _sent()


def test_asking_on_that_entry_itself_is_refused(app):  # noqa: F811
    from backend.utils.llm_nodes import reply_refusal
    anna, ben, root, _mine, _placeholder = _thread("none")
    assert reply_refusal(root, ben.id, "chat") is not None
    anna.default_ai_usage = "chat"
    _db.session.commit()
    assert reply_refusal(root, ben.id, "chat") is None


def _continuation_after(change):
    """Ben's Text-mode turn under Anna's public entry, with a tool call, so
    a continuation follows; *change*(anna_id) runs after the first model
    call. Returns the calls made."""
    from backend.models import NodeContextArtifact, User, UserPrompt
    from backend.tests.test_retrieval_loop import _mk_artifact
    from backend.utils.llm_nodes import AIUsageRefused
    import pytest
    anna, ben, root, _mine, _placeholder = _thread("chat")
    prompt = UserPrompt(user_id=ben.id, prompt_key="textmode", title="P",
                        generated_by="default")
    prompt.set_content("system prompt body")
    _db.session.add(prompt)
    _db.session.flush()
    system = Node(user_id=ben.id, human_owner_id=ben.id, parent_id=root.id,
                  node_type="system", privacy_level="public", ai_usage="chat")
    system.set_content("(system)")
    _db.session.add(system)
    _db.session.flush()
    _db.session.add(NodeContextArtifact(
        node_id=system.id, artifact_type="prompt", artifact_id=prompt.id))
    ask = Node(user_id=ben.id, human_owner_id=ben.id, parent_id=system.id,
               node_type="user", privacy_level="public", ai_usage="chat")
    ask.set_content("BEN ASKS FOR HIS LIST")
    _db.session.add(ask)
    _db.session.flush()
    llm = User.query.filter_by(username="gpt-5").one()
    pending = Node(user_id=llm.id, human_owner_id=ben.id, parent_id=ask.id,
                   node_type="llm", llm_model="gpt-5", llm_task_status="pending",
                   privacy_level="private", ai_usage="chat")
    pending.set_content("[LLM response generation pending...]")
    _db.session.add(pending)
    _mk_artifact(ben.id, "reading-list", "1. Dune", title="Reading List")
    _db.session.commit()
    anna_id = anna.id
    _ScriptedProvider.reset([
        _resp("Let me pull that up.", tool_calls=[{
            "id": "t1", "name": "read_artifact",
            "input": {"kind": "reading-list"}}]),
        _resp("Start with Dune."),
    ])
    original = _ScriptedProvider.get_completion.__func__

    def change_after_first(cls, *args, **kwargs):
        answer = original(cls, *args, **kwargs)
        if len(cls.calls) == 1:
            change(anna_id)
        return answer

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_ScriptedProvider, "get_completion",
                   classmethod(change_after_first))
        try:
            generate_llm_response(_FakeSelf(), ask.id, pending.id, "gpt-5",
                                  ben.id, source_mode="textmode")
        except AIUsageRefused:
            pass   # the task fails the refused continuation and re-raises
    return _ScriptedProvider.calls


def test_an_owner_who_starts_deleting_mid_turn_is_not_sent_on(app):  # noqa: F811
    """Anna starts deleting her account (#269) after the thread was read
    and before the continuation: nothing more is sent."""
    from datetime import datetime
    from backend.models import User

    def start_deleting(anna_id):
        User.query.filter_by(id=anna_id).update(
            {"deleted_at": datetime.utcnow()})
        _db.session.commit()

    calls = _continuation_after(start_deleting)
    first = "\n".join(m["text"] for m in calls[0]["messages"])
    assert "ANNA'S PUBLIC ENTRY" in first
    assert len(calls) == 1, "the continuation is not sent"


def test_control_nothing_changes_and_the_continuation_goes_out(app):  # noqa: F811
    calls = _continuation_after(lambda _anna_id: None)
    assert len(calls) == 2


def test_an_owner_switched_to_none_mid_turn_is_not_sent_on(app):  # noqa: F811
    """The thread was read while Anna's account allowed AI; she sets it to
    None after the first model call and before the continuation: the
    continuation asks again and sends nothing more."""
    from backend.models import NodeContextArtifact, User, UserPrompt
    from backend.tests.test_retrieval_loop import _mk_artifact
    anna, ben, root, _mine, _placeholder = _thread("chat")
    prompt = UserPrompt(user_id=ben.id, prompt_key="textmode", title="P",
                        generated_by="default")
    prompt.set_content("system prompt body")
    _db.session.add(prompt)
    _db.session.flush()
    system = Node(user_id=ben.id, human_owner_id=ben.id, parent_id=root.id,
                  node_type="system", privacy_level="public", ai_usage="chat")
    system.set_content("(system)")
    _db.session.add(system)
    _db.session.flush()
    _db.session.add(NodeContextArtifact(
        node_id=system.id, artifact_type="prompt", artifact_id=prompt.id))
    ask = Node(user_id=ben.id, human_owner_id=ben.id, parent_id=system.id,
               node_type="user", privacy_level="public", ai_usage="chat")
    ask.set_content("BEN ASKS FOR HIS LIST")
    _db.session.add(ask)
    _db.session.flush()
    llm = User.query.filter_by(username="gpt-5").one()
    pending = Node(user_id=llm.id, human_owner_id=ben.id, parent_id=ask.id,
                   node_type="llm", llm_model="gpt-5", llm_task_status="pending",
                   privacy_level="private", ai_usage="chat")
    pending.set_content("[LLM response generation pending...]")
    _db.session.add(pending)
    _mk_artifact(ben.id, "reading-list", "1. Dune", title="Reading List")
    _db.session.commit()
    anna_id = anna.id

    _ScriptedProvider.reset([
        _resp("Let me pull that up.", tool_calls=[{
            "id": "t1", "name": "read_artifact",
            "input": {"kind": "reading-list"}}]),
        _resp("Start with Dune."),
    ])
    original = _ScriptedProvider.get_completion.__func__

    def switch_after_first(cls, *args, **kwargs):
        answer = original(cls, *args, **kwargs)
        if len(cls.calls) == 1:
            User.query.filter_by(id=anna_id).update(
                {"default_ai_usage": "none"})
            _db.session.commit()
        return answer

    import pytest
    from backend.utils.llm_nodes import AIUsageRefused
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_ScriptedProvider, "get_completion",
                   classmethod(switch_after_first))
        # The continuation is refused: the task fails that step (its
        # handler re-raises the refusal, as for an entry set to None
        # mid-turn).
        try:
            generate_llm_response(_FakeSelf(), ask.id, pending.id, "gpt-5",
                                  ben.id, source_mode="textmode")
        except AIUsageRefused:
            pass
    first = "\n".join(m["text"] for m in _ScriptedProvider.calls[0]["messages"])
    assert "ANNA'S PUBLIC ENTRY" in first, "read while her account allowed AI"
    assert len(_ScriptedProvider.calls) == 1, "the continuation is not sent"


def test_a_quote_of_that_entry_is_not_resolved(app):  # noqa: F811
    from backend.utils.quotes import resolve_quotes
    anna, ben, root, _mine, _placeholder = _thread("none")
    text, ids = resolve_quotes(f"Ben quotes {{quote:{root.id}}}", ben.id,
                               for_llm=True)
    assert "ANNA'S PUBLIC ENTRY" not in text
    assert "AI usage not permitted by author" in text
    anna.default_ai_usage = "chat"
    _db.session.commit()
    text, ids = resolve_quotes(f"Ben quotes {{quote:{root.id}}}", ben.id,
                               for_llm=True)
    assert "ANNA'S PUBLIC ENTRY" in text
