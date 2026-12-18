"""Opening a saved reference in a reply follows the account's AI usage.

A saved reference has no AI usage of its own, so the account's Default AI
usage decides for it (privacy.account_allows_ai), as it does for search
and for reading a reference aloud. A reply on an entry set to Chat can
run in an account set to None; there the read_full tool opens no saved
reference by the "External references" switch or by a search label, and
tells the model why, so the reply goes on without it. A reference the
recent raw window names, because one of the user's entries open to AI
quotes it, opens as before. A read delivered on a later turn asks the
account again.

In such an account a saved reference is named or given to a model only
where the person quoted it in an entry of their own: a {quote_ext:N} in
an AI reply stays as written in the recent raw window and in
{user_export}, with and without tools. Accounts that allow AI, and the
user's own data download, are unchanged.

Since Peter's decision of 2026-12-14 ("account ai usage None means no AI
requests go out") a reply does not start at all for an account set to None
(llm_nodes.reply_refusal), and its entries are left out of a reply's
thread. These checks remain for a reply that passed its start and read
its thread while the account allowed AI, and runs on after it was set to
None: the fixture below lets those two checks pass, and the tools ask the
account again.

Runs the real task body through the test_retrieval_loop harness; nothing
reaches a real model.
"""
import json
from datetime import timedelta

import pytest

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _llm_task_mod, generate_llm_response, _FakeSelf,
    _ScriptedProvider, _resp, _build_chain, _fresh, _mk_user,
)
from backend.tests.test_raw_window_duplication import (  # noqa: F401 (fixtures)
    NOW, alice, fake_redis, frozen_export_time, _node, _session,
    _new_session, _window,
)
from backend.tests.test_recent_raw_reference_titles import (
    CLIP_LINE, _chain_with_window, _clip, _earlier_session_quoting, _item,
    _line, _read_then_reply,
)
from backend.extensions import db as _db
from backend.routes.export_data import build_user_export_content


@pytest.fixture(autouse=True)
def reply_started_before_the_switch(monkeypatch):
    """The reply's start check passed, and its thread was read, while the
    account allowed AI; the account is None by the time its tools and the
    rest of its context run."""
    from backend.utils import llm_nodes, privacy
    monkeypatch.setattr(llm_nodes, "account_allows_requests", lambda _u: True)
    monkeypatch.setattr(privacy, "owners_without_ai", lambda _ids: set())
from backend.utils.quotes import reference_name

CLIP_BODY = "THE CLIPPED PAGE BODY"

REFERENCE_TEXT = "THE SAVED PAGE BODY about attention"


def _everything_sent():
    """Every request the reply made, as sent: messages and tools."""
    return json.dumps([{"messages": c["raw"], "tools": c["tools"]}
                       for c in _ScriptedProvider.calls])


def _reply_opening_a_reference(account):
    """An account with one entry set to Chat (the thread's) and one saved
    reference that no entry quotes, External references on; the model
    opens the reference by its name, then answers."""
    alice, _system, user_node, llm_node = _build_chain("textmode")  # noqa: F811
    alice.default_ai_usage = account
    assert alice.external_content_enabled is True
    item = _item(alice, "web_clip", REFERENCE_TEXT, title="A saved page",
                 url="https://example.com/page")
    _db.session.commit()

    _ScriptedProvider.reset([
        _resp("Opening that page.",
              tool_calls=[{"id": "t1", "name": "read_full",
                           "input": {"ref": reference_name(item.id)}}]),
        _resp("Here is my answer."),
    ])
    generate_llm_response(_FakeSelf(), user_node.id, llm_node.id, "gpt-5",
                          alice.id, source_mode="textmode")
    meta = json.loads(_fresh(llm_node.id).tool_calls_meta)
    reads = [e for e in meta if e.get("name") == "read_full"]
    assert len(reads) == 1
    round2 = "\n".join(
        m["text"] for m in _ScriptedProvider.calls[-1]["messages"])
    return reads[0], round2


def test_an_account_set_to_none_opens_no_reference_by_name(app):  # noqa: F811
    """Fails before this change: the switch alone opened the reference
    and its text went out in the second request."""
    read, round2 = _reply_opening_a_reference("none")

    assert read["status"] == "error"
    assert read["error"] == _llm_task_mod.READ_REFERENCE_ACCOUNT_NONE_ERROR
    assert "ref_id" not in read and "url" not in read
    # The model is told why, and the reply goes on.
    assert len(_ScriptedProvider.calls) == 2
    assert _llm_task_mod.READ_REFERENCE_ACCOUNT_NONE_ERROR in round2
    assert REFERENCE_TEXT not in _everything_sent()


@pytest.mark.parametrize("account", ["chat", "train"])
def test_an_account_open_to_ai_opens_it_as_before(app, account):  # noqa: F811
    read, round2 = _reply_opening_a_reference(account)

    assert read["status"] == "success"
    assert read["kind"] == "external"
    assert "named_by_window" not in read
    assert REFERENCE_TEXT in round2


@pytest.mark.parametrize("toggle", [False, True])
def test_a_reference_an_entry_quotes_opens_as_before(app, toggle):  # noqa: F811
    """The window names a reference one of the user's Chat entries quotes:
    that opens as it did, also in an account set to None. A reference no
    entry quotes does not."""
    alice, user_node, llm_node, clip, unquoted = _chain_with_window(toggle)  # noqa: F811
    alice.default_ai_usage = "none"
    _db.session.commit()

    _final, round2 = _read_then_reply(
        alice, user_node, llm_node, reference_name(clip.id), "Read it.")

    assert "THE CLIPPED PAGE BODY" in round2
    read = [e for e in json.loads(_fresh(llm_node.id).tool_calls_meta)
            if e.get("name") == "read_full"][0]
    assert read["named_by_window"] is True
    assert "AN UNQUOTED PAGE BODY" not in _everything_sent()


def test_reads_in_any_order_open_nothing_for_an_account_set_to_none(app):  # noqa: F811,E501
    """Two reads of the same name in one call and a third in the next
    round: none opens, and the text is in no request."""
    alice, _system, user_node, llm_node = _build_chain("textmode")  # noqa: F811
    alice.default_ai_usage = "none"
    item = _item(alice, "web_clip", REFERENCE_TEXT)
    _db.session.commit()
    read = {"name": "read_full", "input": {"ref": reference_name(item.id)}}

    _ScriptedProvider.reset([
        _resp("Opening it.", tool_calls=[dict(read, id="t1"),
                                         dict(read, id="t2")]),
        _resp("Once more.", tool_calls=[dict(read, id="t3")]),
        _resp("Here is my answer."),
    ])
    generate_llm_response(_FakeSelf(), user_node.id, llm_node.id, "gpt-5",
                          alice.id, source_mode="textmode")

    assert len(_ScriptedProvider.calls) == 3
    assert REFERENCE_TEXT not in _everything_sent()
    _db.session.expire_all()
    errors, node_id = [], llm_node.id
    while node_id is not None:
        node = _fresh(node_id)
        errors += [e.get("error") for e in json.loads(
            node.tool_calls_meta or "[]") if e.get("name") == "read_full"]
        node_id = node.continuation_node_id
    assert errors == [_llm_task_mod.READ_REFERENCE_ACCOUNT_NONE_ERROR] * 3


def test_a_name_an_earlier_read_put_in_the_map_asks_the_account(app):  # noqa: F811,E501
    """The first read, while the account allowed AI, puts the name in the
    turn's map. After a switch to None, a second read of that name in the
    same turn opens nothing, and the first read's later delivery gives
    no text."""
    alice, system, user_node, llm_node = _build_chain("textmode")  # noqa: F811
    item = _item(alice, "web_clip", REFERENCE_TEXT)
    _db.session.commit()
    labels = {}

    def read():
        return _llm_task_mod._execute_tool_calls(
            [{"id": "t", "name": "read_full",
              "input": {"ref": reference_name(item.id)}}],
            llm_node, [system, user_node, llm_node], alice.id,
            quote_labels=labels, window_references=frozenset())[0]

    first = read()
    assert first["status"] == "success"
    assert "named_by_window" not in first
    assert reference_name(item.id).upper() in labels

    alice.default_ai_usage = "none"
    _db.session.commit()
    second = read()

    assert second["error"] == _llm_task_mod.READ_REFERENCE_ACCOUNT_NONE_ERROR
    assert _llm_task_mod._retrieval_injection_text(first, alice.id) is None


def _read_by_label(account):
    alice, system, user_node, llm_node = _build_chain("textmode")  # noqa: F811
    alice.default_ai_usage = account
    item = _item(alice, "web_clip", REFERENCE_TEXT)
    _db.session.commit()
    return _llm_task_mod._execute_tool_calls(
        [{"id": "t1", "name": "read_full", "input": {"ref": "A"}}],
        llm_node, [system, user_node, llm_node], alice.id,
        quote_labels={"A": ("external", item.id)})[0]


@pytest.mark.parametrize("account, opens", [("none", False), ("chat", True)])
def test_a_search_label_follows_the_account_too(app, account, opens):  # noqa: F811
    """A label from a search made before the account was set to None."""
    read = _read_by_label(account)

    assert (read["status"] == "success") is opens
    if not opens:
        assert read["error"] == (
            _llm_task_mod.READ_REFERENCE_ACCOUNT_NONE_ERROR)


# ── a read delivered on a later turn ─────────────────────────────────────

def _account_with_reference(account):
    alice, _system, _user_node, _llm_node = _build_chain("textmode")  # noqa: F811
    alice.default_ai_usage = account
    item = _item(alice, "web_clip", REFERENCE_TEXT)
    _db.session.commit()
    return alice, item


@pytest.mark.parametrize("account, delivered", [
    ("none", False), ("chat", True), ("train", True)])
def test_a_later_delivery_asks_the_account_again(app, account, delivered):  # noqa: F811,E501
    """A read or a search made while the account allowed AI, delivered
    on the next turn (_scan_proposal_statuses) after a switch to None,
    gives no reference text."""
    alice, item = _account_with_reference(account)  # noqa: F811
    read = {"name": "read_full", "status": "success", "kind": "external",
            "ref_id": item.id, "ref": reference_name(item.id),
            "user_id": alice.id}
    search = {"name": "semantic_search", "status": "success",
              "query": "attention", "matches": [],
              "ext_matches": [{"item_id": item.id, "score": 0.9}]}

    for tr in (read, search):
        text = _llm_task_mod._retrieval_injection_text(tr, alice.id)
        assert (text is not None and REFERENCE_TEXT in text) is delivered


def test_a_later_delivery_of_a_reference_an_entry_quotes(app):  # noqa: F811
    alice, item = _account_with_reference("none")  # noqa: F811
    read = {"name": "read_full", "status": "success", "kind": "external",
            "ref_id": item.id, "ref": reference_name(item.id),
            "user_id": alice.id, "named_by_window": True}

    assert REFERENCE_TEXT in _llm_task_mod._retrieval_injection_text(
        read, alice.id)


# ── a name answered before any lookup ────────────────────────────────────

@pytest.mark.parametrize("switch", [True, False])
def test_an_account_set_to_none_answers_every_name_alike(app, switch):  # noqa: F811,E501
    """One's own reference, someone else's and an id that does not
    exist: the same answer."""
    alice, system, user_node, llm_node = _build_chain("textmode")  # noqa: F811
    alice.default_ai_usage = "none"
    alice.external_content_enabled = switch
    own = _item(alice, "web_clip", REFERENCE_TEXT)
    bob = _mk_user("bob", approved=True)
    theirs = _item(bob, "web_clip", "BOB'S PAGE")
    _db.session.commit()

    answers = []
    for item_id in (own.id, theirs.id, theirs.id + 1000):
        read = _llm_task_mod._execute_tool_calls(
            [{"id": "t", "name": "read_full",
              "input": {"ref": reference_name(item_id)}}],
            llm_node, [system, user_node, llm_node], alice.id,
            quote_labels={}, window_references=frozenset())[0]
        read.pop("input")
        answers.append(read)

    assert answers[0] == answers[1] == answers[2]
    assert answers[0]["error"] == (
        _llm_task_mod.READ_REFERENCE_ACCOUNT_NONE_ERROR)


# ── named or given only from the person's own entries ────────────────────

# (account, the marker is in an AI reply, the reference goes with it)
WHERE_QUOTED = [
    ("none", True, False),
    # The person's own entry: unchanged, a question for Peter.
    ("none", False, True),
    ("chat", True, True),
    ("chat", False, True),
]


def _quoted_earlier(alice, account, in_reply):  # noqa: F811
    """A clip quoted in an earlier session, in the person's entry or in
    the AI's reply; External references on."""
    alice.default_ai_usage = account
    alice.external_content_enabled = True
    clip = _clip(alice)
    _earlier_session_quoting(alice, clip, llm=in_reply)
    return clip


@pytest.mark.parametrize("account, in_reply, goes", WHERE_QUOTED)
def test_with_tools_the_window_names_only_the_persons_quotes(
        app, alice, account, in_reply, goes):  # noqa: F811
    clip = _quoted_earlier(alice, account, in_reply)
    _system, entry, reply = _new_session(alice)
    _ScriptedProvider.reset([
        _resp("Opening it.",
              tool_calls=[{"id": "t1", "name": "read_full",
                           "input": {"ref": reference_name(clip.id)}}]),
        _resp("Here is my answer."),
    ])
    generate_llm_response(_FakeSelf(), entry.id, reply.id, "gpt-5",
                          alice.id, source_mode="textmode")

    assert _ScriptedProvider.calls[0]["tools"]
    window = _window(_ScriptedProvider.calls[0]["messages"][0]["text"])
    assert (_line(clip, *CLIP_LINE) in window) is goes
    assert (CLIP_BODY in _everything_sent()) is goes
    read = [e for e in json.loads(_fresh(reply.id).tool_calls_meta)
            if e.get("name") == "read_full"][0]
    assert (read["status"] == "success") is goes
    if not goes:
        assert "{quote_ext:%d}" % clip.id in window
        assert read["error"] == (
            _llm_task_mod.READ_REFERENCE_ACCOUNT_NONE_ERROR)


@pytest.mark.parametrize("account, in_reply, goes", WHERE_QUOTED)
def test_without_tools_the_window_gives_only_the_persons_quotes(
        app, alice, frozen_export_time, account, in_reply, goes):  # noqa: F811
    clip = _quoted_earlier(alice, account, in_reply)
    _system, entry = _session(alice, "reflect", NOW - timedelta(hours=1),
                              [("today", 3, False)])
    reply = _node(alice, entry, "[pending]", NOW, llm=True)
    reply.llm_task_status = "pending"
    _db.session.commit()

    _ScriptedProvider.reset([_resp("An answer.")])
    generate_llm_response(_FakeSelf(), entry.id, reply.id, "gpt-5",
                          alice.id)

    assert not _ScriptedProvider.calls[-1]["tools"]
    assert (CLIP_BODY in _everything_sent()) is goes
    if not goes:
        window = _window(_ScriptedProvider.calls[-1]["messages"][0]["text"])
        assert "{quote_ext:%d}" % clip.id in window


@pytest.mark.parametrize("account, in_reply, goes", WHERE_QUOTED)
def test_user_export_gives_only_the_persons_quotes(
        app, alice, account, in_reply, goes):  # noqa: F811
    clip = _quoted_earlier(alice, account, in_reply)
    _system, entry, reply = _new_session(alice)
    entry.set_content("today's entry {user_export?max_export_tokens=5000}")
    _db.session.commit()

    _ScriptedProvider.reset([_resp("An answer.")])
    generate_llm_response(_FakeSelf(), entry.id, reply.id, "gpt-5",
                          alice.id, source_mode="textmode")

    archive = next(m["text"] for m in _ScriptedProvider.calls[-1]["messages"]
                   if "today's entry" in m["text"])
    assert (CLIP_BODY in archive) is goes
    assert (CLIP_BODY in _everything_sent()) is goes
    if not goes:
        assert "{quote_ext:%d}" % clip.id in archive


def test_the_data_download_keeps_every_reference(app, alice):  # noqa: F811
    _quoted_earlier(alice, "none", True)

    assert CLIP_BODY in build_user_export_content(
        alice, filter_ai_usage=False)


def _ai_reply_quoting(alice, account, node_type="llm"):  # noqa: F811
    """An earlier session whose AI reply quotes a clip. Returns (clip,
    reply)."""
    alice.default_ai_usage = account
    alice.external_content_enabled = True
    clip = _clip(alice)
    _system, reply = _session(alice, "textmode", NOW - timedelta(days=2), [
        ("EARLIER ENTRY", 20, False),
        ("Here is what I kept: {quote_ext:%d} and why" % clip.id, 20, True),
    ])
    reply.node_type = node_type
    _db.session.commit()
    return clip, reply


@pytest.mark.parametrize("account, goes", [("none", False), ("chat", True)])
def test_an_ai_reply_not_typed_llm_counts_as_one(app, alice, account, goes):  # noqa: F811,E501
    """A reply the model wrote is known by its model as well as by its
    type (session_helpers.is_llm_node)."""
    clip, reply = _ai_reply_quoting(alice, account, node_type="text")
    assert reply.llm_model
    system, _entry, _reply = _new_session(alice)

    window = _window(_llm_task_mod.render_system_message(system, alice.id))

    assert (_line(clip, *CLIP_LINE) in window) is goes
    assert ("{quote_ext:%d}" % clip.id in window) is not goes


@pytest.mark.parametrize("account, goes", [("none", False), ("chat", True)])
def test_an_entry_quoting_an_ai_reply_in_the_thread(app, alice, account, goes):  # noqa: F811,E501
    """The person's message in this thread quotes an earlier AI reply
    that quotes a reference: in an account set to None, the reply's
    marker stays as written."""
    clip, reply = _ai_reply_quoting(alice, account)
    _system, entry, llm = _new_session(alice)
    entry.set_content("today's entry, see {quote:%d}" % reply.id)
    _db.session.commit()

    _ScriptedProvider.reset([_resp("An answer.")])
    generate_llm_response(_FakeSelf(), entry.id, llm.id, "gpt-5",
                          alice.id, source_mode="textmode")

    message = next(m["text"] for m in _ScriptedProvider.calls[-1]["messages"]
                   if "today's entry" in m["text"])
    assert "Here is what I kept" in message
    assert (CLIP_BODY in _everything_sent()) is goes
    if not goes:
        assert "{quote_ext:%d}" % clip.id in message


@pytest.mark.parametrize("embedded", [True, False])
@pytest.mark.parametrize("account, goes", [("none", False), ("chat", True)])
def test_an_entry_quoting_an_ai_reply_in_an_export(
        app, alice, account, goes, embedded):  # noqa: F811
    """The same in an export that goes to a model, with the quoted reply
    embedded (resolve_quotes_for_export) or resolved directly
    (resolve_quotes)."""
    from backend.routes.export_data import _format_node_text
    clip, reply = _ai_reply_quoting(alice, account)
    _system, entry = _session(alice, "textmode", NOW - timedelta(days=1), [
        ("I keep coming back to {quote:%d}" % reply.id, 20, False)])
    embeds = ({entry.id: {reply.id: reply.get_content()}}
              if embedded else None)

    text = _format_node_text(entry, "1", alice.id, embeds, set(),
                             filter_ai_usage=True)

    assert "Here is what I kept" in text
    assert (CLIP_BODY in text) is goes
    assert ("{quote_ext:%d}" % clip.id in text) is not goes
    # The person's own download keeps it.
    assert CLIP_BODY in _format_node_text(entry, "1", alice.id, embeds,
                                          set(), filter_ai_usage=False)
    assert (CLIP_BODY in build_user_export_content(
        alice, filter_ai_usage=True)) is goes


# ── the user's documents ─────────────────────────────────────────────────

@pytest.mark.parametrize("account, goes", [("none", False), ("chat", True)])
def test_a_document_holding_a_marker(
        app, alice, frozen_export_time, fake_redis, account, goes):  # noqa: F811
    """A memory that quotes a reference, next to an earlier AI reply that
    quotes one: in an account set to None, neither text is in any request
    over two turns, and the pre-warm render is the reply's, byte for
    byte. In an account set to Chat the memory's reference goes as
    before."""
    from backend.tests.test_retrieval_loop import _mk_artifact
    from backend.tests.test_training_key_own_rows import _next_turn
    clip, _reply = _ai_reply_quoting(alice, account)
    memory_clip = _item(alice, "web_clip", "THE MEMORY'S PAGE BODY",
                        title="Kept", url="https://example.com/kept")
    _mk_artifact(alice.id, "memory",
                 "ALICE MEMORY: see {quote_ext:%d}" % memory_clip.id)
    _db.session.commit()
    system, entry, reply = _new_session(alice)

    _ScriptedProvider.reset([_resp("First.")])
    generate_llm_response(_FakeSelf(), entry.id, reply.id, "gpt-5",
                          alice.id, source_mode="textmode")
    first = _ScriptedProvider.calls[-1]["messages"][0]["text"]
    sent = [_everything_sent()]
    follow, nxt = _next_turn(alice, reply.id)
    _ScriptedProvider.reset([_resp("Second.")])
    generate_llm_response(_FakeSelf(), follow.id, nxt.id, "gpt-5",
                          alice.id, source_mode="textmode")
    sent.append(_everything_sent())

    assert "ALICE MEMORY: see" in first
    for request in sent:
        assert ("THE MEMORY'S PAGE BODY" in request) is goes
        assert CLIP_BODY not in request   # a window line with tools
    if not goes:
        assert "{quote_ext:%d}" % memory_clip.id in first
        fake_redis.store.clear()
        assert _llm_task_mod.render_system_message(system, alice.id) == first


# ── the note on the person's marks ───────────────────────────────────────

@pytest.mark.parametrize("account, persons_quote, noted", [
    ("none", False, False),
    ("none", True, True),
    ("chat", False, True),
    ("train", False, True),
])
def test_the_marks_note_names_only_the_persons_quotes(
        app, alice, account, persons_quote, noted):  # noqa: F811
    """The person marked a reference an AI reply in this thread quoted.
    In an account set to None the note on their marks names it only
    when the person quoted it too."""
    from datetime import datetime
    alice.default_ai_usage = account
    clip = _clip(alice)
    clip.read_at = datetime(2026, 12, 1)
    marker = "{quote_ext:%d}" % clip.id
    _system, last = _session(alice, "textmode", NOW - timedelta(hours=1), [
        ("ENTRY ONE" + (" " + marker if persons_quote else ""), 3, False),
        ("I quote " + marker, 3, True),
        ("ENTRY TWO", 3, False),
    ])
    reply = _node(alice, last, "[pending]", NOW, llm=True)
    reply.llm_task_status = "pending"
    _db.session.commit()

    _ScriptedProvider.reset([_resp("An answer.")])
    generate_llm_response(_FakeSelf(), last.id, reply.id, "gpt-5",
                          alice.id, source_mode="textmode")

    note = "The user's marks on references you quoted in this thread"
    sent = _everything_sent()
    assert (note in sent) is noted
    assert ("reference %d (" % clip.id in sent) is noted
