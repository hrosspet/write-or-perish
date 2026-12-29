"""What an answer of a live conversation changes (docs/LIVE-CALL.md,
"Changes during the conversation"): only once the answer stays, beside the
conversation, told again only when it failed.

The real generate_llm_response and the real second task on the harness of
test_live_call_reply."""
import importlib
import json
import sys
import types
from datetime import datetime, timedelta

import pytest

import backend.tasks
from backend.extensions import db as _db
from backend.models import (
    APICostLog, Draft, ExternalItemEmbedding, Node, NodeContextArtifact,
    NodeEmbedding, UserArtifact,
)
from backend.tests.test_live_call_reply import (  # noqa: F401 (fixtures)
    _Provider, _next_turn, _run, _turn, app, call, live, voice,
)
from backend.tests.test_live_streaming import _FakeAudio, _Tool
from backend.tests.test_retrieval_loop import (
    _celery_stub, _fresh, _llm_task_mod, _mk_artifact, _mk_external_item,
    _mk_user, _providers_stub, _resp,
)
from backend.utils import live_call, live_call_changes
from backend.utils.embeddings import pack_vector
from backend.utils.live_call_changes import LATER, NOTES_HEAD, on_screen
from backend.utils.live_call_stream import ReplyView
from backend.utils.live_call_text import (
    HARDER_LINE, HARDER_LINE_HEARD, spoken_part)
from backend.utils.llm_nodes import AIUsageRefused


def _load_task():
    """The second task's module, on the stand-ins of test_retrieval_loop."""
    glue = {"backend.celery_app": _celery_stub,
            "backend.llm_providers": _providers_stub}
    name = "backend.tasks.live_call_changes"
    saved = {k: sys.modules.get(k) for k in (*glue, name)}
    sys.modules.update(glue)
    sys.modules.pop(name, None)
    try:
        return importlib.import_module(name)
    finally:
        for key, value in saved.items():
            if value is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = value


_changes_task = _load_task()

MEMORY = "They like marigolds."
PROPOSAL = "### New Tasks\n- Water the plants\n- Buy milk"


@pytest.fixture
def world(call, monkeypatch):  # noqa: F811
    """The conversation with its second task: ``world.queue`` holds what
    was started, ``world.work()`` carries it out."""
    monkeypatch.setitem(sys.modules, "backend.tasks.llm_completion",
                        _llm_task_mod)
    monkeypatch.setattr(backend.tasks, "llm_completion", _llm_task_mod,
                        raising=False)
    monkeypatch.setattr(_changes_task, "LLMProvider", _Provider)
    monkeypatch.setattr(_changes_task, "flask_app", call)
    monkeypatch.setattr(_changes_task, "PAUSES", (0, 0))
    monkeypatch.setattr(live_call_changes, "SETTLE_WAIT_SECONDS", 0)
    call.config["LIVE_CALL_HARDER_EFFORT"] = "high"
    queue = []
    stub = types.SimpleNamespace(carry_out=types.SimpleNamespace(
        delay=lambda *a: queue.append(a)))
    monkeypatch.setitem(
        sys.modules, "backend.tasks.live_call_changes", stub)
    monkeypatch.setattr(backend.tasks, "live_call_changes", stub,
                        raising=False)

    def work():
        started = list(queue)
        queue.clear()
        for args in started:
            _changes_task.carry_out(*args)
        _db.session.expire_all()
        return len(started)
    call.queue, call.work = queue, work
    return call


def _change(kind="memory", **more):
    return {"id": f"t-{kind}", "name": "update_artifact",
            "input": {"kind": kind, **more}}


def _answers(text, *calls):
    """One script: *text*, then the tool calls."""
    return ([text] * bool(text) + [_Tool(c["name"]) for c in calls],
            _resp(text, tool_calls=list(calls)))


def _entry(owner, text, privacy="private", at=None):
    """An entry of *owner* outside the conversation."""
    node = Node(user_id=owner.id, human_owner_id=owner.id, node_type="user",
                privacy_level=privacy, ai_usage="chat", token_count=5,
                created_at=at or datetime.utcnow())
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def _writes(*calls, text=""):
    """An answer to the second request, which nobody listens to."""
    return ([], _resp(text, tool_calls=list(calls)))


def _entries(node_id, name=None):
    meta = json.loads(_fresh(node_id).tool_calls_meta or "[]")
    return [e for e in meta if name is None or e["name"] == name]


def _latest(alice, kind):
    row = UserArtifact.latest_for(alice.id, kind)
    return row.get_content() if row is not None else None


def _sent(n=-1):
    return json.dumps(_Provider.sent[n]["messages"], ensure_ascii=False)


def _last_words(n=-1):
    return _Provider.sent[n]["messages"][-1]["content"][0]["text"]


def _said():
    return " ".join(text for text, _ in _FakeAudio.spoken)


def _stays(reply, alice):
    live_call_changes.stays(reply.id, alice.id)


def _screen(node_id, alice):
    return on_screen(_fresh(node_id), alice.id,
                     datetime.utcnow() - timedelta(hours=1))


# ── A change ─────────────────────────────────────────────────────────────

class TestAChange:
    def _answered(self, world, *scripts):
        alice, entry, reply = _turn()
        _mk_artifact(alice.id, "memory", MEMORY)
        _db.session.commit()
        _Provider.reset([_answers("Good to know.", _change()), *scripts])
        _run(entry, reply, alice)
        return alice, entry, reply

    def test_only_once_the_answer_stays_and_beside_it(self, world):
        alice, entry, reply = self._answered(world, _writes(_change(
            base_version=1, edits=[{"old_text": "marigolds",
                                    "new_text": "tulips"}])))
        # The answer is whole; nothing is changed, or even asked for yet.
        assert _fresh(reply.id).llm_task_status == "completed"
        assert _said() == "Good to know." and _Provider.calls == 1
        assert _latest(alice, "memory") == MEMORY and not world.queue
        assert _entries(reply.id, LATER)
        _stays(reply, alice)
        _stays(reply, alice)
        assert world.work() == 1
        assert _latest(alice, "memory") == "They like tulips."
        done, = _entries(reply.id, "update_artifact")
        assert done["status"] == "success" and done["status_reported"]
        assert not _entries(reply.id, LATER)
        assert _screen(reply.id, alice) == {
            "proposals": [], "changes": [], "busy": False}
        assert APICostLog.query.filter_by(
            request_type="conversation").count() == 2

    def test_the_second_request_reads_the_conversations_cache(self, world):
        """The same prompt, tools and effort; more effort for this one
        answer only."""
        alice, entry, reply = self._answered(world, _writes(_change(
            base_version=1, updated_content="New.")))
        _stays(reply, alice)
        world.work()
        first, second = _Provider.sent
        n = len(first["messages"])
        assert second["messages"][:n] == first["messages"]
        assert "Good to know." in second["messages"][n]["content"][0]["text"]
        assert "'memory'" in _last_words()
        for same in ("tools", "effort", "prompt_cache_key"):
            assert second[same] == first[same], same
        assert second["turn_effort"] == "high"

    def test_the_page_was_quicker_than_the_answer(self, world):
        """Its voice had begun long before the last word was written."""
        alice, entry, reply = _turn()
        text, asked = "Good to know.", _change("scratchpad")
        _Provider.reset([
            ([text, lambda _: _stays(reply, alice), _Tool("update_artifact")],
             _resp(text, tool_calls=[asked])),
            _writes(_change("scratchpad", updated_content="A note."))])
        _run(entry, reply, alice)
        assert world.work() == 1
        assert _latest(alice, "scratchpad") == "A note."

    def test_an_answer_thrown_away_leaves_nothing(self, world):
        alice, entry, reply = self._answered(world)
        assert live_call.remove_reply(reply.id, alice.id)
        _stays(reply, alice)
        world.work()
        assert _latest(alice, "memory") == MEMORY and _Provider.calls == 1
        assert not any(":changes:" in key for key in world.redis.data)

    def test_thrown_away_after_it_was_taken_up(self, world):
        alice, entry, reply = self._answered(world)
        _stays(reply, alice)
        _fresh(reply.id).deleted_at = datetime.utcnow()
        _db.session.commit()
        world.work()
        assert _latest(alice, "memory") == MEMORY and _Provider.calls == 1

    def test_nobody_heard_it(self, world):
        """The page never said so: the next answer is told, once, and the
        page doesn't wait."""
        alice, entry, reply = self._answered(
            world, _answers("Yes."), _answers("Fine."))
        assert not _screen(reply.id, alice)["busy"]
        second, llm = _next_turn(alice, _fresh(reply.id))
        _run(second, llm, alice)
        assert "Not done" in _last_words()
        assert "update_artifact 'memory'" in _last_words()
        _stays(llm, alice)
        world.work()
        third, llm = _next_turn(alice, _fresh(llm.id))
        _run(third, llm, alice)
        assert "Not done" not in _sent()

    def test_the_text_came_along(self, world):
        """The answer wrote it all: no second request."""
        alice, entry, reply = _turn()
        _Provider.reset([_answers("I'm keeping that.", _change(
            "intentions", updated_content="Learn to swim."))])
        _run(entry, reply, alice)
        _stays(reply, alice)
        world.work()
        assert _latest(alice, "intentions") == "Learn to swim."
        assert _Provider.calls == 1

    def test_two_texts_and_a_read_first(self, world):
        alice, entry, reply = _turn()
        _mk_artifact(alice.id, "reading-list", "- Dune")
        _db.session.commit()
        read = {"id": "r", "name": "read_artifact",
                "input": {"kind": "reading-list"}}
        _Provider.reset([
            _answers("I'll add both.", _change("intentions"),
                     _change("reading-list")),
            _writes(read, _change("intentions", updated_content="Read.")),
            _writes(_change("reading-list", base_version=1,
                            updated_content="- Dune\n- Emma"))])
        _run(entry, reply, alice)
        _stays(reply, alice)
        world.work()
        assert "- Dune" in _last_words()
        assert _latest(alice, "intentions") == "Read."
        assert _latest(alice, "reading-list") == "- Dune\n- Emma"

    def test_nothing_to_change_after_all(self, world):
        alice, entry, reply = self._answered(
            world, _writes(text="[nothing to change]"))
        _stays(reply, alice)
        world.work()
        assert not _entries(reply.id, "update_artifact")
        assert _latest(alice, "memory") == MEMORY

    def test_the_todo_list_is_no_text_of_loores(self, world):
        """Refused at once, without a request, and told."""
        alice, entry, reply = _turn()
        _Provider.reset([_answers("Sure.", _change("todo"))])
        _run(entry, reply, alice)
        _stays(reply, alice)
        world.work()
        assert _Provider.calls == 1
        refused, = _entries(reply.id, "update_artifact")
        assert refused["status"] == "error"
        assert not refused.get("status_reported")

    def test_the_next_answer_knows_what_is_under_way(self, world):
        alice, entry, reply = self._answered(world, _answers("Yes."))
        _stays(reply, alice)
        live_call_changes.settle(live_call_changes.take(reply.id))
        shown = _screen(reply.id, alice)
        assert shown["busy"] and shown["changes"] == [
            {"kind": "memory", "state": "writing",
             "text": "Updating memory…"}]
        second, llm = _next_turn(alice, _fresh(reply.id))
        _run(second, llm, alice)
        assert NOTES_HEAD in _last_words()
        assert "'memory'" in _last_words()
        # Its call is replayed once there is an answer to it.
        assert "tool_use" not in _sent()

    def test_a_server_that_was_restarted(self, world):
        alice, entry, reply = self._answered(world, _answers("Sorry."))
        _stays(reply, alice)
        live_call_changes.settle(live_call_changes.take(reply.id))
        later = live_call_changes.RUNNING_STALE_AFTER + timedelta(minutes=1)
        meta = _entries(reply.id)
        for item in meta:
            if item["name"] == "update_artifact":
                item["began"] = (datetime.utcnow() - later).isoformat()
        _fresh(reply.id).tool_calls_meta = json.dumps(meta)
        _db.session.commit()
        shown = _screen(reply.id, alice)
        assert not shown["busy"]
        assert shown["changes"][0]["state"] == "failed"
        second, llm = _next_turn(alice, _fresh(reply.id))
        _run(second, llm, alice)
        assert "interrupted" in _last_words()


# ── When it fails ────────────────────────────────────────────────────────

class TestAFailure:
    WRONG = {"base_version": 1, "edits": [{"old_text": "roses",
                                           "new_text": "tulips"}]}

    def _after(self, world, *scripts):
        alice, entry, reply = _turn()
        _mk_artifact(alice.id, "memory", MEMORY)
        _db.session.commit()
        _Provider.reset([_answers("Good to know.", _change()), *scripts])
        _run(entry, reply, alice)
        _stays(reply, alice)
        world.work()
        return alice, reply

    def test_again_with_the_current_text(self, world):
        alice, reply = self._after(
            world, _writes(_change(**self.WRONG)),
            _writes(_change(**self.WRONG)),
            _writes(_change(base_version=1, updated_content="Tulips.")))
        assert MEMORY in _last_words()
        assert _latest(alice, "memory") == "Tulips."
        assert _Provider.calls == 4

    def test_after_three_tries_the_next_answer_says_so_once(self, world):
        alice, reply = self._after(
            world, *[_writes(_change(**self.WRONG))] * 3,
            _answers("I couldn't save that. Shall I try again?"),
            _answers("Fine."))
        assert _Provider.calls == 4 and _latest(alice, "memory") == MEMORY
        failed, = _entries(reply.id, "update_artifact")
        assert failed["status"] == "error"
        assert not failed.get("status_reported")
        shown, = _screen(reply.id, alice)["changes"]
        assert (shown["kind"], shown["state"]) == ("memory", "failed")
        second, llm = _next_turn(alice, _fresh(reply.id))
        _run(second, llm, alice)
        assert NOTES_HEAD in _last_words()
        assert "update_artifact failed" in _last_words()
        # Told, once that answer stays.
        assert not _entries(reply.id, "update_artifact")[0].get(
            "status_reported")
        _stays(llm, alice)
        world.work()
        assert not _screen(llm.id, alice)["changes"]
        third, llm = _next_turn(alice, _fresh(llm.id))
        _run(third, llm, alice)
        assert NOTES_HEAD not in _sent()

    def test_the_provider_fails_for_a_moment(self, world):
        alice, reply = self._after(
            world, ([RuntimeError("busy")], None),
            _writes(_change(base_version=1, updated_content="Tulips.")))
        assert _latest(alice, "memory") == "Tulips."

    def test_the_provider_stays_away(self, world):
        alice, reply = self._after(
            world, *[([RuntimeError("busy")], None)] * 3)
        failed, = _entries(reply.id, "update_artifact")
        assert failed["error"] == _changes_task.NO_ANSWER_TEXT

    def test_it_writes_nothing(self, world):
        alice, reply = self._after(world, *[_writes(text="Done!")] * 3)
        assert _Provider.calls == 4
        assert _entries(reply.id, "update_artifact")[0]["status"] == "error"

    def test_changed_by_hand_meanwhile(self, world):
        """The person edits the text while the request runs: their version
        stays, and the change is made on top of it."""
        alice, entry, reply = _turn()
        _mk_artifact(alice.id, "memory", MEMORY)
        _db.session.commit()

        def by_hand(*_):
            _mk_artifact(alice.id, "memory", "They like marigolds a lot.")
            _db.session.commit()
        both = "They like marigolds a lot, and tulips."
        _Provider.reset([
            _answers("Good to know.", _change()),
            ([], _resp("", tool_calls=[_change(
                base_version=1, updated_content="Tulips.")])),
            _writes(_change(base_version=2, updated_content=both))])
        _run(entry, reply, alice)
        by_hand()
        _stays(reply, alice)
        world.work()
        assert "They like marigolds a lot." in _last_words()
        assert _latest(alice, "memory") == both


# ── What may reach a model ───────────────────────────────────────────────

class TestNone:
    def _kept(self, world, meanwhile=None):
        """*meanwhile*(the memory) happens while the answer is written."""
        alice, entry, reply = _turn()
        row = _mk_artifact(alice.id, "memory", MEMORY)
        root = _db.session.get(Node, entry.parent_id)
        _db.session.add(NodeContextArtifact(
            node_id=root.id, artifact_type="user_artifact",
            artifact_id=row.id))
        prompt = root.get_artifact("prompt")
        prompt.set_content("system prompt body {user_memory}")
        _db.session.commit()
        _Provider.reset([(
            ["Good to know.", lambda _: meanwhile and meanwhile(row),
             _Tool("update_artifact")],
            _resp("Good to know.", tool_calls=[_change("scratchpad")]))])
        _run(entry, reply, alice)
        assert MEMORY in _sent()
        return alice, entry, reply, row

    @pytest.mark.parametrize("what", ["account", "entry", "text", "deleted"])
    def test_set_in_the_middle(self, world, what):
        alice, entry, reply, row = self._kept(world)
        if what == "account":
            alice.default_ai_usage = "none"
        elif what == "text":
            _db.session.get(UserArtifact, row.id).ai_usage = "none"
        elif what == "entry":
            _fresh(entry.id).ai_usage = "none"
        else:
            _fresh(entry.id).deleted_at = datetime.utcnow()
        _db.session.commit()
        _stays(reply, alice)
        world.work()
        assert _Provider.calls == 1
        failed, = _entries(reply.id, "update_artifact")
        assert failed["error"] == _changes_task.WITHDRAWN_TEXT
        assert _latest(alice, "scratchpad") is None

    # What was put into the prompt beside the thread itself.

    def _quoting(self, world, whose, *scripts):
        """The person's words quote an entry of *whose*, or a reference
        they saved; the answer changes the scratchpad."""
        alice, entry, reply = _turn()
        if whose == "reference":
            quoted = _mk_external_item(alice.id, "QUOTED", [1.0, 0.0])
        else:
            owner = alice if whose == "own" else _mk_user("bob")
            quoted = _entry(owner, "QUOTED", "private" if owner is alice
                            else "public")
        mark = "quote_ext" if whose == "reference" else "quote"
        entry.set_content(f"Keep this: {{{mark}:{quoted.id}}}")
        _db.session.commit()
        _Provider.reset(list(scripts) or [
            _answers("Good to know.", _change("scratchpad"))])
        return alice, entry, reply, quoted

    CLOSED = [("own", "none"), ("own", "deleted"), ("bob", "none"),
              ("bob", "deleted"), ("bob", "private"), ("bob", "account"),
              ("reference", "gone")]

    @staticmethod
    def _close(quoted, how):
        row = _db.session.get(type(quoted), quoted.id)
        if how == "none":
            row.ai_usage = "none"
        elif how == "deleted":
            row.deleted_at = datetime.utcnow()
        elif how == "private":
            row.privacy_level = "private"
        elif how == "account":
            row.user.default_ai_usage = "none"
        else:
            ExternalItemEmbedding.query.filter_by(item_id=row.id).delete()
            _db.session.delete(row)
        _db.session.commit()

    def _nothing_more(self, world, alice, reply, sent=1):
        """No request after those *sent*, and nothing written."""
        _stays(reply, alice)
        world.work()
        assert _Provider.calls == sent
        assert _entries(reply.id, "update_artifact")[0]["error"] == (
            _changes_task.WITHDRAWN_TEXT)
        assert _latest(alice, "scratchpad") is None

    @pytest.mark.parametrize("whose,how", CLOSED)
    def test_what_they_quoted_was_closed(self, world, whose, how):
        alice, entry, reply, quoted = self._quoting(world, whose)
        _run(entry, reply, alice)
        assert "QUOTED" in _sent()
        self._close(quoted, how)
        self._nothing_more(world, alice, reply)

    @pytest.mark.parametrize("whose,how", CLOSED)
    def test_closed_while_the_answer_is_written(self, world, whose, how):
        """It is in the prompt that is kept, whatever holds when it is
        kept."""
        alice, entry, reply, quoted = self._quoting(world, whose)
        asked = _change("scratchpad")
        _Provider.reset([(
            ["Good to know.", lambda _: self._close(quoted, how),
             _Tool("update_artifact")],
            _resp("Good to know.", tool_calls=[asked]))])
        _run(entry, reply, alice)
        assert "QUOTED" in _sent()
        self._nothing_more(world, alice, reply)

    def test_a_document_closed_while_the_answer_is_written(self, world):
        alice, entry, reply, row = self._kept(
            world, lambda row: self._close(row, "none"))
        self._nothing_more(world, alice, reply)

    @pytest.mark.parametrize("whose,how", CLOSED)
    def test_nor_does_a_step_of_the_same_answer_send_it(
            self, world, whose, how):
        """The answer read something first; its next request would hold
        the quote again."""
        alice, entry, reply, quoted = self._quoting(world, whose)
        _mk_artifact(alice.id, "reading-list", "- Dune")
        _db.session.commit()
        read = {"id": "r", "name": "read_artifact",
                "input": {"kind": "reading-list"}}
        _Provider.reset([
            (["One moment.", lambda _: self._close(quoted, how),
              _Tool("read_artifact")],
             _resp("One moment.", tool_calls=[read])),
            _answers("Dune.")])
        with pytest.raises(AIUsageRefused):
            _run(entry, reply, alice)
        assert _Provider.calls == 1

    def test_what_a_search_found_was_closed(self, world, monkeypatch):
        import backend.utils.embeddings as embeddings
        monkeypatch.setattr(embeddings, "embed_texts",
                            lambda texts, key, **kw: [[1.0, 0.0]])
        alice, entry, reply = _turn()
        found = _entry(alice, "FOUND")
        _db.session.add(NodeEmbedding(
            node_id=found.id, user_id=alice.id, model="test",
            content_hash="h", vector=pack_vector([1.0, 0.0])))
        _db.session.commit()
        _Provider.reset([
            _answers("Let me look.", {"id": "s", "name": "semantic_search",
                                      "input": {"query": "zen"}}),
            _answers("Good to know.", _change("scratchpad"))])
        _run(entry, reply, alice)
        assert "FOUND" in _sent() and _Provider.calls == 2
        self._close(found, "none")
        last = _fresh(_fresh(reply.id).continuation_node_id)
        _stays(reply, alice)
        world.work()
        assert _Provider.calls == 2
        assert _entries(last.id, "update_artifact")[0]["error"] == (
            _changes_task.WITHDRAWN_TEXT)

    def test_what_the_second_request_read_was_closed(
            self, world, monkeypatch):
        """Between its reading and its writing."""
        alice, entry, reply, row = self._kept(world)
        listed = _mk_artifact(alice.id, "reading-list", "- Dune")
        _db.session.commit()
        read = {"id": "r", "name": "read_artifact",
                "input": {"kind": "reading-list"}}
        _Provider.scripts = [_writes(read), _writes(_change(
            "scratchpad", updated_content="Dune."))]
        reads = _changes_task._Writer._read

        def then_closed(writer, calls):
            lines = reads(writer, calls)
            assert "- Dune" in lines[0]
            self._close(listed, "none")
            return lines
        monkeypatch.setattr(_changes_task._Writer, "_read", then_closed)
        self._nothing_more(world, alice, reply, sent=2)

    def test_the_recent_entries_too(self, world):
        """And what the window leaves out doesn't stop a change: a deleted
        entry, one set to None, a quote of one that is closed."""
        alice, entry, reply = _turn()
        root = _db.session.get(Node, entry.parent_id)
        root.get_artifact("prompt").set_content(
            "system prompt body {user_recent_raw}")
        early = datetime.utcnow() - timedelta(days=2)
        shown = _entry(alice, "SHOWN", at=early)
        gone, none = _entry(alice, "GONE", at=early), _entry(
            alice, "CLOSED", at=early)
        _entry(alice, f"And {{quote:{none.id}}} and {{quote:{gone.id}}}",
               at=early)
        self._close(gone, "deleted")
        self._close(none, "none")
        note = _change("scratchpad")
        write = _writes(_change("scratchpad", updated_content="One."))
        _Provider.reset([_answers("Yes.", note), write])
        _run(entry, reply, alice)
        assert "SHOWN" in _sent()
        assert "GONE" not in _sent() and "CLOSED" not in _sent()
        _stays(reply, alice)
        world.work()
        assert _latest(alice, "scratchpad") == "One."
        # The next turn takes the prompt from the cache of renders.
        second, llm = _next_turn(alice, _fresh(reply.id))
        _Provider.scripts = [_answers("Yes.", note), write]
        _run(second, llm, alice)
        self._close(shown, "none")
        _stays(llm, alice)
        world.work()
        assert _Provider.calls == 3
        assert _entries(llm.id, "update_artifact")[0]["error"] == (
            _changes_task.WITHDRAWN_TEXT)

    def test_between_two_tries(self, world):
        alice, entry, reply, row = self._kept(world)

        def none(_):
            _db.session.get(Node, entry.id).ai_usage = "none"
            _db.session.commit()
        _Provider.reset([([none], _resp("", tool_calls=[_change(
            "scratchpad", edits=[{"old_text": "a", "new_text": "b"}])]))])
        _stays(reply, alice)
        world.work()
        assert _Provider.calls == 1
        assert _latest(alice, "scratchpad") is None

    def test_nothing_changed(self, world):
        alice, entry, reply, row = self._kept(world)
        _Provider.scripts = [_writes(_change("scratchpad",
                                             updated_content="A note."))]
        _stays(reply, alice)
        world.work()
        assert _latest(alice, "scratchpad") == "A note."

    def test_over_the_limit(self, world, monkeypatch):
        from backend.utils import spend
        alice, entry, reply, row = self._kept(world)
        monkeypatch.setattr(spend, "user_is_capped", lambda user: True)
        monkeypatch.setattr(_changes_task, "user_is_capped",
                            lambda user: True, raising=False)
        _stays(reply, alice)
        world.work()
        assert _Provider.calls == 1
        assert _entries(reply.id, "update_artifact")[0]["error"] == (
            _changes_task.CAPPED_TEXT)


# ── A proposal ───────────────────────────────────────────────────────────

class TestAProposal:
    TEXT = f"I put that on your screen.\n\n{PROPOSAL}"

    def _proposed(self, world, text=TEXT, *more):
        alice, entry, reply = _turn()
        _Provider.reset([([text[:30], text[30:50], text[50:]], _resp(text)),
                         *more])
        _run(entry, reply, alice)
        return alice, entry, reply

    def test_is_shown_and_not_said(self, world):
        alice, entry, reply = self._proposed(world)
        assert _said() == "I put that on your screen."
        assert _fresh(reply.id).get_content() == self.TEXT
        events = {name: data for name, data, _ in ReplyView(
            reply.id, alice.id).look()}
        assert "New Tasks" not in json.dumps(events)
        # Only an answer that stays has proposed something.
        assert Draft.query.count() == 0
        assert _screen(reply.id, alice)["proposals"] == []
        _stays(reply, alice)
        world.work()
        assert _Provider.calls == 1
        draft, = Draft.query.all()
        assert (draft.label, draft.parent_id) == ("todo_pending", reply.id)
        shown = _screen(reply.id, alice)
        assert not shown["busy"]
        card, = shown["proposals"]
        assert card["node_id"] == reply.id
        assert card["kinds"] == ["propose_todo"]
        assert card["content"] == self.TEXT

    def test_it_changes_and_there_is_one(self, world):
        """They want it different: the next answer's takes its place."""
        better = "Done with the plants.\n\n### New Tasks\n- Buy milk"
        alice, entry, reply = self._proposed(
            world, self.TEXT, ([better], _resp(better)))
        _stays(reply, alice)
        world.work()
        second, llm = _next_turn(alice, _fresh(reply.id),
                                 "The plants are done already.")
        _run(second, llm, alice)
        assert "on their screen" in _last_words()
        # Until that answer stays, the first one does.
        assert _screen(llm.id, alice)["proposals"][0]["node_id"] == reply.id
        _stays(llm, alice)
        world.work()
        shown = _screen(llm.id, alice)["proposals"]
        assert [p["node_id"] for p in shown] == [llm.id]
        assert [d.parent_id for d in Draft.query.all()] == [llm.id]

    def test_a_yes_applies_it_in_the_background(self, world, monkeypatch):
        from backend.routes import todo
        started = []
        monkeypatch.setattr(todo, "todo_merge_refusal", lambda *a: None)
        monkeypatch.setattr(
            todo, "_start_todo_merge", lambda draft, node, user_id, **kw: (
                started.append((node.id, kw)), "task")[1])
        yes = {"id": "y", "name": "apply_todo_changes", "input": {}}
        alice, entry, reply = self._proposed(
            world, self.TEXT, _answers("I'm adding them.", yes))
        _stays(reply, alice)
        world.work()
        second, llm = _next_turn(alice, _fresh(reply.id), "Yes, do that.")
        _run(second, llm, alice)
        assert not started
        _stays(llm, alice)
        world.work()
        assert [node for node, _ in started] == [reply.id]
        done, = _entries(llm.id, "apply_todo_changes")
        assert done["status"] == "success" and done["status_reported"]

    def test_a_yes_to_nothing_is_told(self, world):
        yes = {"id": "y", "name": "apply_todo_changes", "input": {}}
        alice, entry, reply = _turn()
        _Provider.reset([_answers("I'm adding them.", yes),
                         _answers("There was nothing to add.")])
        _run(entry, reply, alice)
        _stays(reply, alice)
        world.work()
        second, llm = _next_turn(alice, _fresh(reply.id))
        _run(second, llm, alice)
        assert "apply_todo_changes failed" in _last_words()

    def test_they_do_not_want_it(self, world):
        no = "[take it off] All right."
        alice, entry, reply = self._proposed(
            world, self.TEXT, ([no], _resp(no)))
        _stays(reply, alice)
        world.work()
        second, llm = _next_turn(alice, _fresh(reply.id), "No, leave it.")
        _run(second, llm, alice)
        assert _fresh(llm.id).get_content() == "All right."
        _stays(llm, alice)
        world.work()
        assert Draft.query.count() == 0
        assert _screen(llm.id, alice)["proposals"] == []

    def test_spoken_over_while_it_was_written(self, world):
        """What was said stays; the next answer is told that the proposal
        is not there."""
        alice, entry, reply = _turn()
        words = "I put that on your screen."
        _Provider.reset([
            ([f"{words}\n\n### New Tasks\n- Water",
              lambda _: live_call.stop_reply(reply.id, alice.id, 12),
              " the plants"], _resp("never")),
            _answers("Here it is again.")])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content().strip() == words and node.heard_chars == 12
        assert Draft.query.count() == 0
        second, llm = _next_turn(alice, node)
        _run(second, llm, alice)
        assert "Not done" in _last_words()

    def test_spoken_over_after_it_was_written(self, world):
        """It is theirs: they heard it begin."""
        alice, entry, reply = self._proposed(world)
        live_call.stop_reply(reply.id, alice.id, 12)
        node = _fresh(reply.id)
        assert node.heard_chars == 12 and node.get_content() == self.TEXT
        _stays(reply, alice)
        world.work()
        assert _screen(reply.id, alice)["proposals"]

    def test_words_after_it_are_no_words(self, world):
        self._proposed(world, f"{self.TEXT}\n\n### Note\nYou can do it.")
        assert _said() == "I put that on your screen."

    def test_a_heading_that_is_none(self):
        text = "Two things:\n# one\nAnd two."
        assert spoken_part(text) == text
        assert spoken_part("Yes.\n### New", final=False) == "Yes.\n"


# ── An answer without words ──────────────────────────────────────────────

class TestWithoutWords:
    def test_it_is_asked_for_them(self, world):
        alice, entry, reply = _turn()
        _Provider.reset([_answers(PROPOSAL),
                         _answers("Here are two tasks.")])
        _run(entry, reply, alice)
        assert _said() == "Here are two tasks."
        assert _fresh(reply.id).get_content() == (
            f"Here are two tasks.\n\n{PROPOSAL}")
        assert _fresh(reply.id).continuation_node_id is None

    def test_only_a_change(self, world):
        alice, entry, reply = _turn()
        _Provider.reset([
            _answers("", _change("intentions")),
            _answers("I'm adding that."),
            _writes(_change("intentions", updated_content="Swim."))])
        _run(entry, reply, alice)
        assert _said() == "I'm adding that."
        _stays(reply, alice)
        world.work()
        assert _latest(alice, "intentions") == "Swim."

    def test_it_has_none_then_either(self, world):
        alice, entry, reply = _turn()
        _Provider.reset([_answers(PROPOSAL), _answers("")])
        _run(entry, reply, alice)
        assert _Provider.calls == 2
        assert _fresh(reply.id).get_content().endswith(PROPOSAL)
        assert spoken_part(_fresh(reply.id).get_content()).strip()

    def test_a_change_beside_a_read(self, world):
        """The read is answered at once, the change waits."""
        alice, entry, reply = _turn()
        _mk_artifact(alice.id, "reading-list", "- Dune")
        _db.session.commit()
        read = {"id": "r", "name": "read_artifact",
                "input": {"kind": "reading-list"}}
        _Provider.reset([
            _answers("Let me look.", read, _change("scratchpad")),
            _answers("Dune is on it.")])
        _run(entry, reply, alice)
        assert "- Dune" in _last_words()
        assert "update_artifact" in _last_words()
        last = _fresh(reply.id).continuation_node_id
        assert _entries(last, LATER)[0]["kinds"] == ["scratchpad"]
        assert _latest(alice, "scratchpad") is None


# ── More effort ──────────────────────────────────────────────────────────

class TestThinkHarder:
    ASKS = "[think harder] Give me a moment."

    def test_the_same_words_again_with_more(self, world):
        alice, entry, reply = _turn()
        _Provider.reset([([self.ASKS[:7], self.ASKS[7:]], _resp(self.ASKS)),
                         _answers("Here is why."), _answers("Yes.")])
        _run(entry, reply, alice)
        first = _fresh(reply.id)
        last = _fresh(first.continuation_node_id)
        assert first.get_content() == "Give me a moment."
        assert last.get_content() == "Here is why."
        assert [t for t, _ in _FakeAudio.spoken] == [
            "Give me a moment.", "Here is why."]
        one, two = _Provider.sent
        assert "turn_effort" not in one
        assert (two["effort"], two["turn_effort"]) == ("low", "high")
        assert two["messages"][:len(one["messages"])] == one["messages"]
        assert HARDER_LINE_HEARD in _last_words()
        # For this one: the next answer is as fast as before.
        second, llm = _next_turn(alice, last)
        _run(second, llm, alice)
        assert "turn_effort" not in _Provider.sent[-1]

    def test_from_now_on(self, world):
        alice, entry, reply = _turn()
        text = "[think harder from now on] I'll take my time."
        _Provider.reset([([text], _resp(text)), _answers("Here is why."),
                         _answers("And here."), _answers("Yes.")])
        started = entry.created_at.replace(microsecond=0)
        _run(entry, reply, alice, started=started)
        last = _fresh(_fresh(reply.id).continuation_node_id)
        second, llm = _next_turn(alice, last)
        _run(second, llm, alice, started=started)
        assert _Provider.sent[-1]["turn_effort"] == "high"
        assert _Provider.calls == 3
        # A new conversation starts as every one does.
        third, after = _next_turn(alice, _fresh(llm.id))
        third.created_at = datetime.utcnow() + timedelta(seconds=5)
        _db.session.commit()
        _run(third, after, alice,
             started=third.created_at.replace(microsecond=0))
        assert "turn_effort" not in _Provider.sent[-1]

    def test_without_the_sentence(self, world):
        alice, entry, reply = _turn()
        _Provider.reset([(["[think harder]"], _resp("[think harder]")),
                         _answers("Here is why.")])
        _run(entry, reply, alice)
        assert _fresh(reply.id).get_content() == "Here is why."
        assert HARDER_LINE in _last_words()
        assert _Provider.sent[-1]["turn_effort"] == "high"

    def test_where_there_is_no_effort_to_raise(self, world):
        world.config["LIVE_CALL_EFFORT"] = ""
        alice, entry, reply = _turn()
        _Provider.reset([_answers("Here is why.")])
        _run(entry, reply, alice)
        assert "[think harder]" not in _sent()


# ── Text that others wrote ───────────────────────────────────────────────

def test_a_write_waits_for_them_and_not_the_conversation(world, monkeypatch):
    from backend.utils import foreign_text
    from backend.utils.tool_approvals import pending_for_user, waiting_in_thread
    monkeypatch.setattr(foreign_text, "history_by_others",
                        lambda *a, **k: {"quote"})
    alice, entry, reply = _turn()
    _Provider.reset([
        _answers("I'm adding that.", _change("intentions")),
        _writes(_change("intentions", updated_content="Swim."))])
    _run(entry, reply, alice)
    _stays(reply, alice)
    world.work()
    assert _latest(alice, "intentions") is None
    shown = _screen(reply.id, alice)
    assert not shown["busy"] and shown["changes"][0]["state"] == "waiting"
    waiting, = pending_for_user(alice.id, [reply.id])
    assert waiting["kind"] == "intentions"
    node = _fresh(reply.id)
    # A new conversation is refused, as Voice is; this one goes on.
    assert waiting_in_thread(alice.id, node) == 1
    assert waiting_in_thread(alice.id, node, before=entry.created_at) == 0


def test_another_persons_answer(world):
    alice, entry, reply = _turn()
    _Provider.reset([_answers(PROPOSAL), _answers("Two tasks.")])
    _run(entry, reply, alice)
    _stays(reply, alice)
    world.work()
    bob = _mk_user("bob")
    _db.session.commit()
    assert _screen(reply.id, alice)["proposals"]
    assert _screen(reply.id, bob)["proposals"] == []
