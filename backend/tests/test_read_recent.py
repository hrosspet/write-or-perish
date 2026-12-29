"""The recent entries are read with a tool, not sent on every turn (Peter,
2026-12-29).

1. The default agentic prompt has no raw window in a thread that starts
   with a memory the AI may read, and has it as before in one that starts
   without. The thread keeps what it started with; the reply, the pre-warm
   and the thread page agree on it. A prompt that names {user_recent_raw}
   itself keeps the window. Where the prompt has the window, the thread
   doesn't get the tool.
2. read_recent(tokens) reads recent entries on demand by the window's
   rules, the newest conversation first.
3. It reads up to now, also what other conversations got since this one
   began, and never what the reply has in its context: the entries above
   it.
4. What it can't show (entries in other people's threads, a long quote,
   deleted entries, a prompt edited in its thread) takes no room from the
   person's own entries.

Runs the real task body through the test_retrieval_loop harness; nothing
reaches a real model.
"""
import json
from datetime import timedelta

import pytest

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _llm_task_mod, generate_llm_response, _FakeSelf,
    _ScriptedProvider, _mk_user, _mk_artifact, _resp,
)
from backend.tests.test_raw_window_duplication import (  # noqa: F401 (fixtures)
    AGENTIC, DEFAULT_AGENTIC, NOW, frozen_export_time, fake_redis, _node,
    _session, _new_session, _render, _window,
)
from backend.tests.test_raw_window_thin import _text
from backend.tests.test_recent_raw_reference_titles import CLIP_TEXT, _clip
from backend.tests.test_training_key_payload import keys, _keys_used  # noqa: F401,E501
from backend.extensions import db as _db
from backend.models import (
    Node, NodeContextArtifact, ShareDraft, UserPrompt,
)
from backend.utils import read_recent
from backend.utils.context_artifacts import attach_context_artifacts
from backend.utils.quotes import reference_name
from backend.utils.recent_entries import (
    RAW_WINDOW_BLOCK, RAW_WINDOW_PIN, READ_WITH_TOOL, SHOWN_BELOW,
    fill_recent_markers,
)

MEMORY = "ALICE MEMORY: works at a bakery"


@pytest.fixture
def ann(app):  # noqa: F811
    """A person whose sessions run on the default prompt."""
    user = _mk_user("alice", approved=True, plan="alpha")
    _mk_user("gpt-5", twitter_id="llm-gpt-5")
    for key in ("textmode", "voice"):
        row = UserPrompt(user_id=user.id, prompt_key=key, title=key.title(),
                         generated_by="default")
        row.set_content(DEFAULT_AGENTIC)
        _db.session.add(row)
    _db.session.commit()
    return user


def _remember(user, text=MEMORY, **kwargs):
    row = _mk_artifact(user.id, "memory", text, **kwargs)
    _db.session.commit()
    return row


def _yesterday(user, label="YESTERDAY"):
    return _session(user, "textmode", NOW - timedelta(days=1), [
        (f"{label} ENTRY", 20, False), (f"{label} REPLY", 20, True)])


def _answer(user, entry, reply, *responses, model="gpt-5", mode="textmode"):
    """The turn, answered with *responses*; the messages of its last call."""
    _ScriptedProvider.reset(list(responses) or [_resp("An answer.")])
    generate_llm_response(_FakeSelf(), entry.id, reply.id, model, user.id,
                          source_mode=mode)
    _db.session.expire_all()
    return [m["text"] for m in _ScriptedProvider.calls[-1]["messages"]]


def _calls_read_recent(call_id="t1", **inp):
    return _resp("I'm looking at our recent conversations.", tool_calls=[
        {"id": call_id, "name": "read_recent", "input": inp}])


def _read(user, entry, reply, **inp):
    """What the model gets for read_recent(**inp) in this turn."""
    messages = _answer(user, entry, reply, _calls_read_recent(**inp),
                       _resp("There it is."))
    return messages[-1]


# ── 1. The prompt ────────────────────────────────────────────────────────

def _without_memory(user):
    pass


def _with_an_empty_memory(user):
    _remember(user, "  \n")


def _with_a_memory_kept_from_ai(user):
    _remember(user, "an earlier version the AI could read")
    _remember(user, ai_usage="none")


def test_a_thread_with_a_memory_carries_no_window(app, ann):  # noqa: F811
    _remember(ann)
    _yesterday(ann)
    system, _entry, _reply = _new_session(ann)

    text = _render(system, ann)

    assert MEMORY in text and READ_WITH_TOOL in text
    assert "YESTERDAY" not in text
    assert "recent_raw_data" not in text and "{recent_entries" not in text
    assert "</user_recent_context>\n\n<user_intentions>" in text
    assert not system.has_artifact(RAW_WINDOW_PIN)


@pytest.mark.parametrize("prepare", [
    _without_memory, _with_an_empty_memory, _with_a_memory_kept_from_ai])
def test_a_thread_without_a_memory_carries_the_window(app, ann, prepare):  # noqa: F811,E501
    prepare(ann)
    _yesterday(ann)
    system, _entry, _reply = _new_session(ann)

    text = _render(system, ann)

    window = _window(text)
    assert "YESTERDAY ENTRY" in window and "YESTERDAY REPLY" in window
    assert SHOWN_BELOW in text and READ_WITH_TOOL not in text
    assert "read_recent" not in text
    assert "{recent_entries" not in text and MEMORY not in text


def test_the_window_block_is_where_and_as_it_was():
    """Without a memory the prompt's data part is the one it had."""
    filled = fill_recent_markers(DEFAULT_AGENTIC, with_window=True)
    assert ("</user_recent_context>\n\n<recent_raw_data>\nThe last ~10,000 "
            "tokens of raw entries (uncompressed).") in filled
    assert ("\n{user_recent_raw}\n</recent_raw_data>\n\n<user_intentions>"
            in filled)
    assert "{user_recent_raw}" not in fill_recent_markers(
        DEFAULT_AGENTIC, with_window=False)


def test_a_running_thread_keeps_what_it_started_with(app, ann):  # noqa: F811
    """A memory written, or kept from AI, while the thread runs changes
    nothing: the window neither goes nor comes."""
    _mk_artifact(ann.id, "scratchpad", "notes")   # pinned, like the memory
    _yesterday(ann)
    system, _entry, _reply = _new_session(ann)
    with_window = system.get_content()
    memory = _remember(ann)
    later, _entry, _reply = _new_session(ann)
    without = later.get_content()
    _db.session.expire_all()
    assert system.get_content() == with_window
    assert "YESTERDAY ENTRY" in _window(_render(system, ann))

    memory.ai_usage = "none"
    _db.session.commit()
    _db.session.expire_all()
    assert later.get_content() == without
    assert "YESTERDAY" not in _render(later, ann)


@pytest.mark.parametrize("remembers", [True, False])
def test_the_reply_and_the_pre_warm_send_the_same_bytes(
        app, ann, frozen_export_time, fake_redis, remembers):  # noqa: F811
    if remembers:
        _remember(ann)
    _yesterday(ann)
    system, entry, reply = _new_session(ann)

    sent = _answer(ann, entry, reply)[0]

    assert sent == _render(system, ann)
    assert ("YESTERDAY ENTRY" in sent) is not remembers


def _prompt_with_the_window(user):
    """A person's own edited prompt, and the prompt of every thread that
    was running before the change."""
    row = UserPrompt.query.filter_by(
        user_id=user.id, prompt_key="textmode").one()
    row.set_content(AGENTIC)


def test_a_prompt_that_names_the_window_keeps_it(app, ann):  # noqa: F811
    _remember(ann)
    _yesterday(ann)
    _prompt_with_the_window(ann)
    system, _entry, _reply = _new_session(ann)

    assert "YESTERDAY ENTRY" in _window(_render(system, ann))
    assert not system.has_artifact(RAW_WINDOW_PIN)


def test_the_thread_page_shows_the_prompt_that_was_sent(app, ann):  # noqa: F811
    """The node's text is the prompt with its window or without: what the
    page shows, and what an edit of the prompt is compared with."""
    from backend.routes.nodes import _context_artifact_fields
    _yesterday(ann)
    with_window, _entry, _reply = _new_session(ann)
    _remember(ann)
    without, _entry, _reply = _new_session(ann)

    assert RAW_WINDOW_BLOCK in with_window.get_content()
    assert "recent_raw" in _context_artifact_fields(with_window, ann.id)
    assert without.get_content() == fill_recent_markers(
        DEFAULT_AGENTIC, with_window=False)
    assert "recent_raw" not in _context_artifact_fields(without, ann.id)


def test_a_prompt_edited_in_its_thread_keeps_the_threads_choice(app, ann):  # noqa: F811
    """The prompt's text is the node's own then, with no linked prompt."""
    system, _entry, _reply = _new_session(ann)
    NodeContextArtifact.query.filter_by(
        node_id=system.id, artifact_type="prompt").delete()
    system.set_content("MINE. {recent_entries_place}\n\n{recent_entries_window}")
    _db.session.commit()
    assert system.get_content() == f"MINE. {SHOWN_BELOW}\n\n{RAW_WINDOW_BLOCK}"


def test_a_message_that_names_a_marker_stays_as_written(app, ann):  # noqa: F811
    _system, entry, _reply = _new_session(ann)
    entry.set_content("what is {recent_entries_window}?")
    attach_context_artifacts(entry.id, ann.id)
    _db.session.commit()
    assert entry.get_content() == "what is {recent_entries_window}?"


def _tools_of(user, entry, reply):
    """The names of the tools the reply is offered."""
    _answer(user, entry, reply)
    return [t["name"] for t in _ScriptedProvider.calls[0]["tools"]]


def _started_without_a_memory(user):
    return _new_session(user)


def _under_an_edited_prompt(user):
    _remember(user)
    _prompt_with_the_window(user)
    return _new_session(user)


def _with_the_window_edited_into_the_thread(user):
    _remember(user)
    system, entry, reply = _new_session(user)
    system.prompt_key = "textmode"
    NodeContextArtifact.query.filter_by(
        node_id=system.id, artifact_type="prompt").delete()
    system.set_content("MINE. {user_recent_raw}")
    _db.session.commit()
    return system, entry, reply


@pytest.mark.parametrize("start", [
    _started_without_a_memory, _under_an_edited_prompt,
    _with_the_window_edited_into_the_thread])
def test_a_thread_with_the_window_gets_no_tool(app, ann, start):  # noqa: F811
    """The tool says that the entries aren't in the context. The other
    tools stay, in their order: a thread from before the change sends the
    list it had."""
    _yesterday(ann)
    _system, entry, reply = start(ann)

    names = _tools_of(ann, entry, reply)

    assert names == [
        t["name"] for t in _llm_task_mod.gated_voice_tools(app.config)
        if t["name"] != "read_recent"]


def test_the_tool_neither_comes_nor_goes_in_a_running_thread(app, ann):  # noqa: F811,E501
    """A memory written, or kept from AI, while the thread runs."""
    _system, entry, reply = _new_session(ann)
    memory = _remember(ann)
    assert "read_recent" not in _tools_of(ann, entry, reply)

    _system, entry, reply = _new_session(ann)
    memory.ai_usage = "none"
    _db.session.commit()
    assert "read_recent" in _tools_of(ann, entry, reply)


def test_a_message_that_names_the_window_leaves_the_tool(app, ann):  # noqa: F811
    """Only the session's prompt decides: it is all the pre-warm sees."""
    _remember(ann)
    _system, entry, reply = _new_session(ann)
    entry.set_content("what do you make of {user_recent_raw}")
    _db.session.commit()
    assert "read_recent" in _tools_of(ann, entry, reply)


@pytest.mark.parametrize("remembers", [True, False])
def test_the_pre_warm_offers_the_replys_tools(
        app, ann, fake_redis, monkeypatch, remembers):  # noqa: F811
    monkeypatch.setitem(app.config, "SUPPORTED_MODELS", {
        **app.config["SUPPORTED_MODELS"],
        "claude-test": {"provider": "anthropic", "api_model": "claude-x"},
    })
    warmed = []

    def _call_anthropic(api_model, messages, api_key, **kw):
        warmed.append(kw["tools"])
        return {"content": "", "input_tokens": 1, "output_tokens": 1,
                "total_tokens": 2}
    monkeypatch.setattr(_ScriptedProvider, "_call_anthropic",
                        staticmethod(_call_anthropic), raising=False)
    if remembers:
        _remember(ann)
    system, entry, reply = _new_session(ann)

    result = _llm_task_mod.prewarm_anthropic_cache(
        system.id, ann.id, "claude-test")
    assert result["status"] == "ok", result
    _answer(ann, entry, reply, model="claude-test")

    assert warmed == [_ScriptedProvider.calls[0]["tools"]]
    assert ("read_recent" in [t["name"] for t in warmed[0]]) is remembers


# ── 2. The tool ──────────────────────────────────────────────────────────

def test_it_is_a_reading_tool_with_or_without_search(app, ann, monkeypatch):  # noqa: F811,E501
    assert "read_recent" in _llm_task_mod.RETRIEVAL_TOOLS
    _remember(ann)
    _system, entry, reply = _new_session(ann)
    assert "read_recent" in _tools_of(ann, entry, reply)
    monkeypatch.setitem(app.config, "SEMANTIC_SEARCH_AGENTIC", False)
    assert "read_recent" in [
        t["name"] for t in _llm_task_mod.gated_voice_tools(app.config)]


@pytest.mark.parametrize("value, read", [
    (1000, 1000), (4000, 4000), (10000, 10000), (1, 1000), (-5, 1000),
    (250000, 10000), ("3000", 3000), (2500.7, 2500), (None, 1000),
    ("a lot", 1000), (float("inf"), 1000), ([], 1000),
])
def test_the_amount_stays_within_its_limits(value, read):
    assert read_recent.amount(value) == read


@pytest.mark.parametrize("inp, asked", [
    ({"tokens": 3000}, None), ({"tokens": "3000"}, None), ({}, None),
    ({"tokens": 50}, "50"), ({"tokens": 99999}, "99999"),
    ({"tokens": "a lot"}, "a lot"),
])
def test_an_amount_that_was_changed_is_kept_for_the_answer(app, ann, inp, asked):  # noqa: F811,E501
    system, _entry, _reply = _new_session(ann)
    record = read_recent.call_record(inp, system)
    assert record.get("asked") == asked


def test_it_reads_the_last_conversations_newest_first(app, ann):  # noqa: F811
    _remember(ann)
    _session(ann, "voice", NOW - timedelta(days=3), [
        (_text("THREE DAYS AGO", 1500), 1500, False)])
    _yesterday(ann)
    _system, entry, reply = _new_session(ann)

    little = _read(ann, entry, reply, tokens=1000)

    assert "YESTERDAY ENTRY" in little and "YESTERDAY REPLY" in little
    assert little.index("YESTERDAY ENTRY") < little.index("YESTERDAY REPLY")
    assert "THREE DAYS AGO" not in little
    assert "today's entry" not in little
    day = (NOW - timedelta(days=1)).strftime("%Y-%m-%d")
    assert f"tokens, {day} to {day}." in little
    assert ("There is more before these; the next entry back is about 1500 "
            "tokens long. To read on, call read_recent with a larger "
            "amount.") in little
    # The entries alone: no line for a session's prompt or artifacts.
    assert "[System Prompt:" not in little and "[Artifact" not in little

    first = _db.session.get(Node, reply.id)
    record = json.loads(first.tool_calls_meta)[0]
    assert record["name"] == "read_recent" and record["status"] == "success"
    assert record["tokens"] == 1000 and "asked" not in record
    assert "YESTERDAY" not in first.tool_calls_meta
    assert first.get_content() == "I'm looking at our recent conversations."
    assert _db.session.get(
        Node, first.continuation_node_id).get_content() == "There it is."


def test_more_reads_further_back(app, ann):  # noqa: F811
    _remember(ann)
    _session(ann, "voice", NOW - timedelta(days=3), [
        (_text("THREE DAYS AGO", 1500), 1500, False)])
    _yesterday(ann)
    _system, entry, reply = _new_session(ann)

    much = _read(ann, entry, reply, tokens=50000)

    # The newest conversation first.
    assert much.index("YESTERDAY ENTRY") < much.index("THREE DAYS AGO")
    assert "You asked for 50000; the tool reads 1000 to 10000." in much
    assert "There is nothing earlier that you may read." in much


def test_it_gives_the_entries_the_window_gave(app, ann):  # noqa: F811
    _yesterday(ann)
    system, entry, reply = _new_session(ann)
    window = _window(_render(system, ann))
    start = window.index("## [1.1] ")
    entries = window[start:window.index("\n\n---", start)]
    assert "YESTERDAY ENTRY" in entries and "YESTERDAY REPLY" in entries
    assert entries in _read(ann, entry, reply, tokens=10000)


def test_entries_kept_from_ai_and_deleted_ones_stay_out(app, ann):  # noqa: F811
    _remember(ann)
    _system, last = _yesterday(ann)
    kept = _node(ann, None, "KEPT FROM AI", NOW - timedelta(hours=5), 10)
    kept.ai_usage = "none"
    _node(ann, None, "DELETED", NOW - timedelta(hours=4), 10, deleted=True)
    _new, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=5000)

    assert "YESTERDAY ENTRY" in text
    assert "KEPT FROM AI" not in text and "DELETED" not in text


def test_a_long_newest_entry_is_read_whole(app, ann):  # noqa: F811
    _remember(ann)
    _session(ann, "voice", NOW - timedelta(days=1), [
        (_text("A LONG MORNING", 3000) + "THE END", 3000, False)])
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "A LONG MORNING" in text and "THE END" in text


def test_an_entry_longer_than_the_most_is_named_not_denied(app, ann):  # noqa: F811
    _remember(ann)
    _start, last = _session(ann, "voice", NOW - timedelta(days=1), [
        (_text("AN HOUR OF TALKING", 12000), 12000, False)])
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert text == (
        "[read_recent: the most recent entry alone is about 12000 tokens "
        "long, more than the tool reads at once. read_full opens it "
        f"(ref {last.id}).]")


def test_an_entry_out_of_reach_behind_a_short_one(app, ann):  # noqa: F811
    _remember(ann)
    _session(ann, "voice", NOW - timedelta(days=1), [
        (_text("AN HOUR OF TALKING", 12000), 12000, False),
        ("A SHORT REPLY", 5, True)])
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "A SHORT REPLY" in text and "AN HOUR OF TALKING" not in text
    long_one = Node.query.filter_by(token_count=12000).one()
    assert ("the next entry back is about 12000 tokens long. read_full "
            f"opens it (ref {long_one.id}).") in text


def test_nothing_to_read_is_a_plain_sentence(app, ann):  # noqa: F811
    _remember(ann)
    _system, entry, reply = _new_session(ann)
    assert _read(ann, entry, reply, tokens=2000) == read_recent.NOTHING_TO_READ


def test_other_peoples_markers_stay_as_written(app, ann):  # noqa: F811
    _remember(ann)
    bob = _mk_user("bob", approved=True)
    secret = _node(ann, None, "A PAGE BOB QUOTED", NOW - timedelta(days=9), 5)
    mine = _node(ann, None, "MY PUBLIC ENTRY", NOW - timedelta(days=1), 5)
    theirs = _node(bob, mine, "look: {quote:%d}" % secret.id,
                   NOW - timedelta(hours=20), 5)
    for node in (mine, theirs):
        node.privacy_level = "public"
    _db.session.commit()
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "look: {quote:%d}" % secret.id in text
    assert "\ue000" not in text and "\ue001" not in text


def test_a_reference_it_names_opens_and_can_be_quoted(app, ann):  # noqa: F811
    """As one the window names: with the "External references" switch off
    too, where only a named one opens."""
    _remember(ann)
    ann.external_content_enabled = False
    clip = _clip(ann)
    _session(ann, "textmode", NOW - timedelta(days=1), [
        ("MY NOTE on {quote_ext:%d}" % clip.id, 20, False)])
    _system, entry, reply = _new_session(ann)
    name = reference_name(clip.id)

    messages = _answer(
        ann, entry, reply, _calls_read_recent(tokens=1000),
        _resp("Opening it.", tool_calls=[
            {"id": "t2", "name": "read_full", "input": {"ref": name}}]),
        _resp("Here: {quote:%s}" % name))

    assert f'read_full "{name}" opens it' in messages[-3]
    assert CLIP_TEXT.strip() in messages[-1]
    last = Node.query.order_by(Node.id.desc()).first()
    assert last.get_content() == "Here: {quote_ext:%d}" % clip.id


def test_what_it_reads_decides_the_key(app, ann, keys):  # noqa: F811
    """An entry marked Chat, read into a Train account's thread: the call
    that carries it goes out on the chat key; the one before did not."""
    _remember(ann, ai_usage="train")
    ann.default_ai_usage = "train"
    _session(ann, "textmode", NOW - timedelta(days=1), [
        ("A CHAT ENTRY", 20, False)])
    system, entry, reply = _new_session(ann)
    for node in (system, entry, reply):
        node.ai_usage = "train"
    _db.session.commit()

    text = _read(ann, entry, reply, tokens=1000)

    assert "A CHAT ENTRY" in text
    assert _keys_used() == ["sk-train", "sk-chat"]


def test_a_call_delivered_on_the_next_turn(app, ann):  # noqa: F811
    """A turn that ran out of rounds leaves its last call to the next one:
    what was above it stays out there too, and it names no reference by a
    name that turn could not open."""
    _remember(ann)
    clip = _clip(ann)
    _session(ann, "textmode", NOW - timedelta(days=1), [
        ("MY NOTE on {quote_ext:%d}" % clip.id, 20, False)])
    _system, _entry, reply = _new_session(ann)
    record = {"name": "read_recent",
              **read_recent.call_record({"tokens": 1000}, reply)}

    text = _llm_task_mod._retrieval_injection_text(record, ann.id)

    assert "MY NOTE on" in text and "today's entry" not in text
    assert f'read_full "{reference_name(clip.id)}"' not in text


# ── 3. Recent now, and never what the reply has in its context ───────────

def _thread_of_three_days(user):
    """A thread started three days ago whose reply is asked for now, and a
    newer thread beside it. (its system node, today's entry, the reply)."""
    system, last = _session(user, "textmode", NOW - timedelta(days=3), [
        ("OWN ENTRY", 20, False), ("OWN REPLY", 20, True)])
    _session(user, "voice", NOW - timedelta(days=1), [
        ("NEWER THREAD ENTRY", 20, False), ("NEWER THREAD REPLY", 20, True)])
    entry = _node(user, last, "OWN QUESTION TODAY",
                  NOW - timedelta(minutes=5), 20)
    reply = _node(user, entry, "[pending]", NOW, llm=True)
    reply.llm_task_status = "pending"
    _db.session.commit()
    return system, entry, reply


def test_a_long_thread_reads_what_a_newer_one_says(app, ann):  # noqa: F811
    """The tool reads up to now; the window without a memory still ends
    where its thread began."""
    _yesterday(ann, label="WEEK")   # one day old: newer than the thread
    _session(ann, "voice", NOW - timedelta(days=6), [
        ("OLDER THREAD ENTRY", 20, False)])
    system, entry, reply = _thread_of_three_days(ann)

    text = _read(ann, entry, reply, tokens=5000)

    for shown in ("NEWER THREAD ENTRY", "NEWER THREAD REPLY", "WEEK ENTRY",
                  "OLDER THREAD ENTRY"):
        assert shown in text, shown
    assert text.index("NEWER THREAD ENTRY") < text.index("OLDER THREAD ENTRY")
    assert "OWN" not in text
    window = _window(_render(system, ann))
    assert "OLDER THREAD ENTRY" in window
    assert "NEWER THREAD" not in window and "WEEK" not in window


def test_the_prompt_of_a_thread_ignores_a_newer_one(
        app, ann, frozen_export_time):  # noqa: F811
    system, _entry, _reply = _thread_of_three_days(ann)
    before = _render(system, ann)
    _session(ann, "voice", NOW - timedelta(hours=2), [
        ("WRITTEN SINCE", 20, False)])
    assert _render(system, ann) == before


def test_what_is_beside_the_replys_own_line_is_read(app, ann):  # noqa: F811
    """The entries above the reply are in its context, also those above
    its session's prompt. Another session under the same entry, and
    another answer to it, are in neither: they are read like any other
    conversation."""
    _remember(ann)
    first = _node(ann, None, "OWN FIRST ENTRY", NOW - timedelta(days=4), 20)
    session, last = _session(ann, "voice", NOW - timedelta(days=3), [
        ("OWN SESSION ENTRY", 20, False), ("OWN SESSION REPLY", 20, True)])
    session.parent_id = first.id
    _node(ann, first, "ANOTHER ANSWER", NOW - timedelta(days=2), 20, llm=True)
    beside, _last = _session(ann, "textmode", NOW - timedelta(days=1), [
        ("SESSION BESIDE", 20, False), ("REPLY BESIDE", 20, True)])
    beside.parent_id = first.id
    entry = _node(ann, last, "OWN QUESTION", NOW - timedelta(minutes=5), 20)
    reply = _node(ann, entry, "[pending]", NOW, llm=True)
    reply.llm_task_status = "pending"
    _db.session.commit()

    text = _read(ann, entry, reply, tokens=10000)

    for shown in ("ANOTHER ANSWER", "SESSION BESIDE", "REPLY BESIDE"):
        assert shown in text, shown
    assert "OWN" not in text
    assert "There is nothing earlier that you may read." in text


def test_the_thread_alone_is_nothing_to_read(app, ann):  # noqa: F811
    _remember(ann)
    _start, last = _session(ann, "textmode", NOW - timedelta(days=3), [
        ("OWN ENTRY", 20, False), ("OWN REPLY", 20, True)])
    reply = _node(ann, last, "[pending]", NOW, llm=True)
    reply.llm_task_status = "pending"
    _db.session.commit()
    assert _read(ann, last, reply,
                 tokens=10000) == read_recent.NOTHING_TO_READ


def test_a_share_published_from_the_thread_stays_out(app, ann):  # noqa: F811
    """Its text is in the thread; what people answered to it is not."""
    _remember(ann)
    bob = _mk_user("bob", approved=True)
    _system, entry, reply = _new_session(ann)
    public = _node(ann, None, "THE SHARED PIECE", NOW - timedelta(minutes=9), 20)
    answer = _node(bob, public, "BOB'S ANSWER", NOW - timedelta(minutes=4), 20)
    for node in (public, answer):
        node.privacy_level = "public"
    share = ShareDraft(user_id=ann.id, content="THE SHARED PIECE",
                       source_node_id=entry.id, public_node_id=public.id,
                       status="published")
    _db.session.add(share)
    _db.session.commit()

    text = _read(ann, entry, reply, tokens=1000)
    assert "BOB'S ANSWER" in text and "THE SHARED PIECE" not in text

    # Published from another thread, it is another thread's text.
    share.source_node_id = None
    _db.session.commit()
    record = {"name": "read_recent",
              **read_recent.call_record({"tokens": 1000}, entry)}
    assert "THE SHARED PIECE" in _llm_task_mod._retrieval_injection_text(
        record, ann.id)


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_what_is_still_being_written_stays_out(app, ann, status):  # noqa: F811
    _remember(ann)
    _start, said = _session(ann, "voice", NOW - timedelta(hours=3), [
        ("SAID ELSEWHERE", 20, False)])
    unfinished = _node(ann, said, "HALF A REPLY", NOW - timedelta(minutes=2),
                       20, llm=True)
    unfinished.llm_task_status = status
    recording = _node(ann, None, "[Voice note – transcription pending]",
                      NOW - timedelta(minutes=1), 9)
    recording.transcription_status = status
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "SAID ELSEWHERE" in text
    assert "HALF A REPLY" not in text and "transcription pending" not in text


def test_two_calls_in_one_turn_may_read_the_same(app, ann):  # noqa: F811
    _remember(ann)
    _yesterday(ann)
    _system, entry, reply = _new_session(ann)
    messages = _answer(
        ann, entry, reply, _calls_read_recent(tokens=1000),
        _calls_read_recent("t2", tokens=4000), _resp("There it is."))
    assert len([m for m in messages if "YESTERDAY ENTRY" in m]) == 2


def test_an_entry_in_someone_elses_thread_is_not_named(app, ann):  # noqa: F811
    """As in the window: only the person's own threads are read, so
    nothing is said about the size of an entry the tool never shows."""
    _remember(ann)
    bob = _mk_user("bob", approved=True)
    theirs = _node(bob, None, "BOB'S PAGE", NOW - timedelta(days=2), 20)
    mine = _node(ann, theirs, "MY COMMENT", NOW - timedelta(days=1), 20)
    for node in (theirs, mine):
        node.privacy_level = "public"
    _system, entry, reply = _new_session(ann)
    assert _read(ann, entry, reply, tokens=1000) == read_recent.NOTHING_TO_READ


def test_a_thread_with_a_new_entry_comes_before_a_later_one(app, ann):  # noqa: F811,E501
    """Newest first goes by what was written last, not by when a thread
    began."""
    _remember(ann)
    _start, last = _session(ann, "voice", NOW - timedelta(days=5), [
        ("LONG THREAD START", 20, False)])
    _yesterday(ann)
    _node(ann, last, "LONG THREAD TODAY", NOW - timedelta(hours=2), 20)
    _system, entry, reply = _new_session(ann)
    text = _read(ann, entry, reply, tokens=1000)
    assert (text.index("LONG THREAD START") < text.index("LONG THREAD TODAY")
            < text.index("YESTERDAY ENTRY"))


# ── 4. What it can't show takes no room ──────────────────────────────────

def _in_bobs_thread(user, *entries, when=NOW - timedelta(hours=5)):
    """*user*'s public *entries*, (text, tokens), under Bob's page."""
    bob = _mk_user("bob", approved=True)
    page = _node(bob, None, "BOB'S PAGE", when - timedelta(hours=1), 20)
    mine = [_node(user, page, text, when + timedelta(minutes=i), tokens)
            for i, (text, tokens) in enumerate(entries)]
    for node in [page, *mine]:
        node.privacy_level = "public"
    _db.session.commit()
    return bob


def test_entries_in_other_peoples_threads_hide_nothing(app, ann):  # noqa: F811
    """However many tokens of them are the newest."""
    _remember(ann)
    _yesterday(ann)
    _in_bobs_thread(ann, ("A LONG COMMENT", 12000), ("ANOTHER ONE", 30000),
                    ("A SHORT ONE", 5))
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "YESTERDAY ENTRY" in text and "YESTERDAY REPLY" in text
    assert "COMMENT" not in text and "ONE" not in text
    assert "There is nothing earlier that you may read." in text


def test_it_fills_the_amount_past_them(app, ann):  # noqa: F811
    """With own entries before and after: both are there, and the next one
    back is an own one."""
    _remember(ann)
    _session(ann, "voice", NOW - timedelta(days=3), [
        (_text("THREE DAYS AGO", 1500), 1500, False)])
    _yesterday(ann)
    _in_bobs_thread(ann, ("A LONG COMMENT", 25000))
    _session(ann, "voice", NOW - timedelta(hours=3), [
        ("THIS MORNING", 20, False)])
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "THIS MORNING" in text and "YESTERDAY ENTRY" in text
    assert "the next entry back is about 1500 tokens long" in text


def test_the_walk_back_has_an_end_and_says_so(app, ann, monkeypatch):  # noqa: F811
    monkeypatch.setattr(read_recent, "MAX_PASSES", 1)
    monkeypatch.setattr(read_recent, "FIRST_PASS_TOKENS", 1000)
    _remember(ann)
    _yesterday(ann)
    comment = NOW - timedelta(hours=5)
    _in_bobs_thread(ann, ("A LONG COMMENT", 1500), when=comment)
    _system, entry, reply = _new_session(ann)
    assert _read(ann, entry, reply, tokens=1000) == (
        f"[read_recent: there is nothing to read back to "
        f"{comment:%Y-%m-%d}, and the tool looks no further.]")

    _start, _last = _session(ann, "voice", NOW - timedelta(hours=3), [
        ("THIS MORNING", 20, False)])
    _system, entry, reply = _new_session(ann)
    text = _read(ann, entry, reply, tokens=1000)
    assert "THIS MORNING" in text and "YESTERDAY" not in text
    assert f"The tool looked no further back than {comment:%Y-%m-%d}." in text


def test_a_long_quote_is_cut_not_the_entry_that_quotes_it(app, ann):  # noqa: F811
    _remember(ann)
    _yesterday(ann)
    long_one = _node(ann, None, _text("AN OLD ESSAY", 12000),
                     NOW - timedelta(days=90), 12000)
    _node(ann, None, "WHAT I WROTE THEN: {quote:%d}" % long_one.id,
          NOW - timedelta(hours=3), 10)
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "WHAT I WROTE THEN" in text and "AN OLD ESSAY" in text
    assert "YESTERDAY ENTRY" in text and "YESTERDAY REPLY" in text
    assert ("[The quote is cut here: the quoted entry is about 12000 tokens "
            f"long. read_full opens it (ref {long_one.id}).]") in text
    assert ("the next entry back is about 12000 tokens long. read_full "
            f"opens it (ref {long_one.id}).") in text
    # A quarter of the amount, and not the text it was cut from.
    assert 900 < text.count("w" * 10) * 10 < 1100


def test_the_quotes_of_one_entry_share_the_room(app, ann):  # noqa: F811
    """Also with a quote inside a quote. What gets no room is named."""
    _remember(ann)
    _yesterday(ann)
    old = NOW - timedelta(days=90)
    inner = _node(ann, None, _text("INNER", 4000), old, 4000)
    outer = _node(ann, None, "OUTER {quote:%d}" % inner.id,
                  old + timedelta(days=1), 5)
    last = _node(ann, None, _text("LAST QUOTED", 4000),
                 old + timedelta(days=2), 4000)
    _node(ann, None, "LOOK {quote:%d} AND {quote:%d}" % (outer.id, last.id),
          NOW - timedelta(hours=3), 10)
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "LOOK" in text and "OUTER" in text and "YESTERDAY ENTRY" in text
    # One of the two long ones has the room that is left; the other is
    # named by its author and time.
    assert ("INNER" in text) is not ("LAST QUOTED" in text)
    assert text.count("[Quoted entry by User (alice)") == 1
    assert text.count("The quote is cut here") == 1


def test_an_entry_as_long_as_the_amount_keeps_its_place(app, ann):  # noqa: F811
    """With no room left for what it quotes."""
    _remember(ann)
    quoted = _node(ann, None, _text("AN OLD ESSAY", 2000),
                   NOW - timedelta(days=90), 2000)
    _node(ann, None, _text("ALL MORNING {quote:%d}" % quoted.id, 9880),
          NOW - timedelta(hours=3), 9880)
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=10000)

    assert "ALL MORNING [Quoted entry by User (alice)" in text
    assert "AN OLD ESSAY" not in text


def test_an_entry_only_quoted_does_not_come_back_whole(app, ann):  # noqa: F811
    """An older entry that lost its place to a quote, and is quoted
    itself: the text stays within the amount, and names it as the next
    one back."""
    _remember(ann)
    note = _node(ann, None, _text("OLD NOTE", 190), NOW - timedelta(days=90),
                 190)
    own = _node(ann, None, _text("TWO DAYS AGO", 720), NOW - timedelta(days=2),
                720)
    _node(ann, None, "SEE {quote:%d} AND {quote:%d}" % (note.id, own.id),
          NOW - timedelta(hours=3), 10)
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "SEE" in text and "OLD NOTE" in text
    assert text.count("TWO DAYS AGO") == 1   # in the quote, cut
    assert text.count("w" * 10) * 10 < 4 * 260
    assert ("the next entry back is about 720 tokens long. To read on, call "
            "read_recent with a larger amount.") in text


@pytest.mark.parametrize("tokens, larger", [(9000, True), (10000, False)])
def test_no_larger_amount_is_named_at_the_most(app, ann, tokens, larger):  # noqa: F811,E501
    """Also where a long quote took the older entries' room, so that what
    is shown is far below the amount."""
    _remember(ann)
    essay = _node(ann, None, _text("AN OLD ESSAY", 6000),
                  NOW - timedelta(days=90), 6000)
    older = [_node(ann, None, _text(f"ENTRY {i}", 200),
                   NOW - timedelta(days=1, minutes=i), 200)
             for i in range(60)]
    _node(ann, None, "WHAT I WROTE THEN: {quote:%d}" % essay.id,
          NOW - timedelta(hours=3), 10)
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=tokens)

    assert "WHAT I WROTE THEN" in text and "ENTRY 0 " in text
    shown = [n for i, n in enumerate(older) if f"ENTRY {i} " in text]
    following = older[len(shown)]
    assert "the next entry back is about 200 tokens long." in text
    assert ("call read_recent with a larger amount" in text) is larger
    assert (f"read_full opens it (ref {following.id})." in text) is not larger


def test_a_prompt_edited_in_its_thread_takes_no_room(app, ann):  # noqa: F811
    """Its text is the node's own, with its size; the tool doesn't show
    it."""
    _remember(ann)
    system, _last = _yesterday(ann)
    system.prompt_key = "textmode"
    NodeContextArtifact.query.filter_by(
        node_id=system.id, artifact_type="prompt").delete()
    system.set_content(_text("MY OWN PROMPT", 9000))
    system.token_count = 9000
    _session(ann, "voice", NOW - timedelta(days=3), [
        (_text("THREE DAYS AGO", 1500), 1500, False)])
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=10000)

    assert "YESTERDAY ENTRY" in text and "THREE DAYS AGO" in text
    assert "MY OWN PROMPT" not in text
    assert "Continuation of thread" not in text


def test_deleted_entries_are_not_walked_through(app, ann, monkeypatch):  # noqa: F811,E501
    """More of them than one selection passes hide nothing."""
    import backend.routes.export_data as export_data
    monkeypatch.setattr(export_data, "MAX_WINDOW_DELETED_ROWS", 2)
    _remember(ann)
    _yesterday(ann)
    for i in range(4):
        _node(ann, None, "DELETED", NOW - timedelta(hours=5, minutes=i), 10,
              deleted=True)
    _db.session.commit()
    _system, entry, reply = _new_session(ann)

    text = _read(ann, entry, reply, tokens=1000)

    assert "YESTERDAY ENTRY" in text and "DELETED" not in text
