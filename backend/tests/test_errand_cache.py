"""The private requests of an errand begin like the reply's request in the
same session, so that the provider's cache is read, and nothing can be
called in them (A.240). Read off the requests themselves, as they arrive at
a server that plays the provider."""
import copy
import json

import pytest

from backend.models import APICostLog, Errand, Node, UserPrompt
from backend.tests.errand_world import (  # noqa: F401
    DIARY, NOTE, _db, app, entry, ines, play, real_app, says)
from backend.tests.test_retrieval_loop import (
    _FakeSelf, _llm_task_mod, generate_llm_response)
from backend.utils import errand_private
from backend.utils.context_artifacts import attach_context_artifacts

PROMPT = "You are Loore.\n<intentions>\n{user_intentions}\n</intentions>"


@pytest.fixture
def session(app, ines, monkeypatch):  # noqa: F811
    """A Text session: its prompt, and the task that writes replies, run
    against the played provider."""
    from backend.llm_providers import LLMProvider, PromptTooLongError
    for name, value in (("flask_app", app), ("LLMProvider", LLMProvider),
                        ("PromptTooLongError", PromptTooLongError)):
        monkeypatch.setattr(_llm_task_mod, name, value)
    prompt = UserPrompt(user_id=ines.id, prompt_key="textmode", title="Text",
                        generated_by="default")
    prompt.set_content(PROMPT)
    _db.session.add(prompt)
    _db.session.flush()
    top = entry(ines, PROMPT)
    attach_context_artifacts(top.id, ines.id, prompt_record=prompt)
    _db.session.commit()
    return top


def reply(ines, parent, model):  # noqa: F811
    node = entry(ines, "...", parent, model)
    node.llm_task_status = "pending"
    _db.session.commit()
    generate_llm_response(_FakeSelf(), parent.id, node.id, model, ines.id,
                          source_mode="textmode")
    _db.session.expire_all()
    return _db.session.get(Node, node.id)


def asked(ines, node, model, may_go_on=lambda: None):  # noqa: F811
    errand = Errand(user_id=ines.id, node_id=node.id, state="writing",
                    offer_node_id=node.id, model_id=model)
    _db.session.add(errand)
    _db.session.commit()
    return errand_private.ask(errand, ines, "Write the note.",
                              errand_private.NOTE_REQUEST, may_go_on)


def bare(messages):
    """Messages without the cache's marks, which are no part of them."""
    messages = copy.deepcopy(messages)
    for message in messages:
        for block in message["content"]:
            block.pop("cache_control", None)
    return messages


def marked(messages):
    return [i for i, message in enumerate(messages)
            if any("cache_control" in b for b in message["content"])]


def test_an_anthropic_request_begins_like_the_reply(
        ines, session, play):  # noqa: F811
    model = "claude-opus-5.6"
    fake = play(says("First."), says("Second."), says(NOTE))
    first = reply(ines, entry(ines, DIARY, session), model)
    second = reply(ines, entry(ines, "And the form?", first), model)
    assert asked(ines, second, model)
    before, after = (r["body"] for r in fake.requests[1:])
    # The same tools and system prompt, then the same conversation.
    assert json.dumps(after["tools"]) == json.dumps(before["tools"])
    assert after["system"] == before["system"]
    assert after["model"] == before["model"]
    kept = marked(before["messages"])
    # The reply's own marks: the prompt, the reply before, the last entry.
    assert kept == [0, 2, 3]
    assert (bare(after["messages"])[:kept[-1] + 1]
            == bare(before["messages"])[:kept[-1] + 1])
    # Read there, and written once more at the session's end.
    assert marked(after["messages"]) == [0, 3, 4]
    assert "Second." in after["messages"][4]["content"][0]["text"]


def test_nothing_can_be_called_in_an_anthropic_request(
        app, ines, session, play):  # noqa: F811
    from backend.tasks.llm_completion import gated_voice_tools
    model = "claude-opus-5.6"
    tool = gated_voice_tools(app.config)[0]["name"]
    fake = play(says("Yes."), says(NOTE))
    said = reply(ines, entry(ines, DIARY, session), model)
    asked(ines, said, model)
    request = fake.requests[1]
    names = [t["name"] for t in request["body"]["tools"]]
    assert tool in names
    # The last word of the request takes every one of them away.
    *others, last = request["body"]["messages"]
    assert last == {"role": "system", "content": [
        {"type": "tool_removal",
         "tool": {"type": "tool_reference", "name": name}}
        for name in names]}
    assert others[-1]["role"] == "user"
    assert others[-1]["content"][0]["text"] == "Write the note."
    headers = {k.lower(): v for k, v in request["headers"].items()}
    assert headers["anthropic-beta"] == "inline-tools-2026-09-15"


def test_nothing_can_be_called_in_an_openai_request(
        ines, session, play):  # noqa: F811
    model = "gpt-6.3-astra"
    fake = play(says("Yes."), says(NOTE))
    said = reply(ines, entry(ines, DIARY, session), model)
    asked(ines, said, model)
    before, after = (r["body"] for r in fake.requests)
    assert after["tools"] == before["tools"] and after["tools"]
    assert after["tool_choice"] == "none" and "tool_choice" not in before
    assert after["prompt_cache_key"] == before["prompt_cache_key"]
    # Prompt and entry are the same; the reply's notes come after them.
    assert after["input"][:2] == before["input"][:2]


@pytest.mark.parametrize("model", ["claude-opus-4.7", "claude-sonnet-4.6"])
def test_an_older_model_gets_no_tools_at_all(
        ines, session, play, model):  # noqa: F811
    fake = play(says(NOTE))
    asked(ines, entry(ines, "Yes.", entry(ines, DIARY, session), model),
          model)
    body = fake.requests[0]["body"]
    assert "tools" not in body
    assert {m["role"] for m in body["messages"]} == {"user", "assistant"}
    # With marks of its own: the next request of the errand reads them.
    assert marked(body["messages"]) == [0, 1, 2]


@pytest.mark.parametrize("model", ["claude-opus-5.6", "gpt-6.3-astra"])
def test_a_provider_that_turns_that_down_gets_no_tools(
        ines, session, play, model):  # noqa: F811
    looks = []
    fake = play(lambda request: 400 if request["body"].get("tools")
                else says(NOTE))
    said = entry(ines, "Yes.", entry(ines, DIARY, session), model)
    assert asked(ines, said, model, lambda: looks.append(1))
    first, second = (r["body"] for r in fake.requests)
    assert first["tools"] and "tools" not in second
    assert "tool_choice" not in second
    assert "anthropic-beta" not in {
        k.lower() for k in fake.requests[1]["headers"]}
    # Looked at before and after the session was read for each of them, and
    # one row for the one that is paid.
    assert len(looks) == 4 and APICostLog.query.count() == 1


def test_a_session_without_tools_has_none_here(ines, play):  # noqa: F811
    fake = play(says(NOTE))
    model = "claude-opus-5.6"
    asked(ines, entry(ines, "Yes.", entry(ines, DIARY), model), model)
    assert "tools" not in fake.requests[0]["body"]


def test_a_tool_that_the_model_calls_all_the_same_does_nothing(
        ines, session, monkeypatch):  # noqa: F811
    from backend import llm_providers as lp
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(
        lambda *args, **kwargs: {
            "content": "", "input_tokens": 1, "output_tokens": 1,
            "tool_calls": [{"id": "1", "name": "update_artifact", "input": {
                "kind": "memory", "content": "x"}}]}))
    model = "claude-opus-5.6"
    said = entry(ines, "Yes.", entry(ines, DIARY, session), model)
    before = Node.query.count()
    assert asked(ines, said, model) == ""
    assert Node.query.count() == before


class Kept:
    """What Redis does for the prompt's render: it keeps the bytes."""

    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.store[key] = value


@pytest.mark.parametrize("prompt_key, with_tools", [
    ("textmode", True), ("my_own", False)])
def test_the_same_bytes_up_to_the_replys_last_mark(
        ines, play, monkeypatch, session, prompt_key,  # noqa: F811
        with_tools):
    """A prompt with everything of the person's in it, some of which names
    the moment it was rendered at: tools, system text and messages of the
    two requests, as they leave."""
    from backend.utils import prompt_cache
    kept = Kept()
    monkeypatch.setattr(prompt_cache, "_client", lambda config: kept)
    entry(ines, "An evening before.")
    text = PROMPT + "\n{user_profile}\n{user_recent_raw}\n{user_memory}"
    prompt = UserPrompt(user_id=ines.id, prompt_key=prompt_key,
                        title="Mine", generated_by="user")
    prompt.set_content(text)
    _db.session.add(prompt)
    _db.session.flush()
    top = entry(ines, text)
    attach_context_artifacts(top.id, ines.id, prompt_record=prompt)
    _db.session.commit()
    model = "claude-opus-5.6"
    fake = play(says("First."), says("Second."), says(NOTE))
    first = reply(ines, entry(ines, DIARY, top), model)
    second = reply(ines, entry(ines, "And the form?", first), model)
    assert asked(ines, second, model)
    before, after = (r["body"] for r in fake.requests[1:])
    assert bool(before.get("tools")) is with_tools
    assert "Export Date" in before["messages"][0]["content"][0]["text"]
    for part in ("model", "tools", "system"):
        assert json.dumps(before.get(part)) == json.dumps(after.get(part))
    # A session without tools has no marks: then all of it.
    marks = marked(before["messages"])
    assert bool(marks) is with_tools
    last = marks[-1] + 1 if marks else len(before["messages"])
    assert last >= 3
    assert json.dumps(bare(after["messages"])[:last]) == (
        json.dumps(bare(before["messages"])[:last]))
    # The errand's request looks from a mark at most twenty blocks behind.
    assert not marks or any(
        last - 1 <= at <= last + 18 for at in marked(after["messages"]))
    # One render for both: a second one would name another moment.
    assert len([key for key in kept.store
                if key.startswith(prompt_cache._KEY_PREFIX + f"{top.id}:")
                ]) == 1


def own_prompt(ines, text, **columns):  # noqa: F811
    prompt = UserPrompt(user_id=ines.id, prompt_key="textmode",
                        title="Mine", generated_by="user")
    prompt.set_content(text)
    _db.session.add(prompt)
    _db.session.flush()
    top = entry(ines, text, **columns)
    attach_context_artifacts(top.id, ines.id, prompt_record=prompt)
    _db.session.commit()
    return top


def saved(ines, text):  # noqa: F811
    from backend.models import ExternalItem
    item = ExternalItem(user_id=ines.id, source="web_clip",
                        external_id="clip", author_handle="a page")
    item.set_content(text)
    _db.session.add(item)
    _db.session.commit()
    return item


def key_of(request):
    return {k.lower(): v for k, v in request["headers"].items()}["x-api-key"]


def test_a_prompt_of_ones_own_quotes_what_the_reply_quotes(
        ines, session, play):  # noqa: F811
    """What a person's own prompt quotes stands in the errand's request as
    in the reply's; what is closed to AI stands in neither."""
    model, kind = "claude-opus-5.6", {"ai_usage": "train"}
    said = entry(ines, "The hall is ours on Fridays.", **kind)
    closed = entry(ines, "Nobody may read this.", ai_usage="none")
    item = saved(ines, "Rooms are let for a year.")
    top = own_prompt(ines, PROMPT + (
        f"\n{{quote:{said.id}}}\n{{quote:{closed.id}}}"
        f"\n{{quote_ext:{item.id}}}"), **kind)
    fake = play(says("Yes."), says(NOTE))
    answer = reply(ines, entry(ines, DIARY, top, **kind), model)
    assert asked(ines, answer, model)
    before, after = (r["body"]["messages"] for r in fake.requests)
    assert bare(after)[:2] == bare(before)[:2]
    text = after[0]["content"][0]["text"]
    assert "The hall is ours on Fridays." in text
    assert "Rooms are let for a year." in text
    assert "Nobody may read this." not in json.dumps(after)
    assert "{quote" not in text


@pytest.mark.parametrize("usage, key", [
    ("train", "k-train"), ("chat", "k-chat")])
def test_a_quoted_entry_has_its_say_about_the_key(
        ines, session, play, usage, key):  # noqa: F811
    said = entry(ines, "The hall is ours on Fridays.", ai_usage=usage)
    top = own_prompt(ines, f"You are Loore. {{quote:{said.id}}}",
                     ai_usage="train")
    fake = play(says(NOTE))
    model = "claude-opus-5.6"
    asked(ines, entry(ines, "Yes.", entry(
        ines, DIARY, top, ai_usage="train"), model, ai_usage="train"), model)
    assert key_of(fake.requests[0]) == key


def test_a_quoted_entry_closed_meanwhile_is_read_again(
        ines, session, play):  # noqa: F811
    said = entry(ines, "The hall is ours on Fridays.")
    top = own_prompt(ines, f"You are Loore. {{quote:{said.id}}}")
    looks = []

    def look():
        looks.append(1)
        if len(looks) == 2:     # read, not yet sent
            said.ai_usage = "none"
            _db.session.commit()
    fake = play(says(NOTE))
    model = "claude-opus-5.6"
    asked(ines, entry(ines, "Yes.", entry(ines, DIARY, top), model), model,
          look)
    assert len(looks) == 4
    assert "The hall is ours" not in json.dumps(fake.requests[0]["body"])


def test_an_archive_is_named_as_missing(ines, session, play):  # noqa: F811
    entry(ines, "An evening long ago.")
    top = own_prompt(ines, "You are Loore. {user_export?days=30}")
    fake = play(says(NOTE))
    model = "claude-opus-5.6"
    asked(ines, entry(ines, "Yes.", entry(ines, DIARY, top), model), model)
    text = json.dumps(fake.requests[0]["body"]["messages"][0])
    assert "(the archive is not part of this request)" in text
    assert "user_export" not in text and "long ago" not in text
