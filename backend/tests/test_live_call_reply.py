"""A live call's reply in the task that writes every reply
(docs/LIVE-CALL.md, utils/live_call_reply.py): its settings, its stop at
every moment, ``[listening]``, what the model is told of an interrupted
reply, and that nothing half-written is left.

The real generate_llm_response on the test_live_streaming harness."""
import json
import threading
import time
import types
from datetime import datetime, timedelta

import pytest
from flask import Flask

from backend.tests import live_call_redis
from backend.tests.test_live_streaming import (  # noqa: F401 (fixtures)
    _FakeAudio, _LiveProvider, _Tool, _chunks, live, voice,
)
from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    _FakeSelf, _build_chain, _db, _fresh, _llm_task_mod, _mk_user, _resp, app,
)
from backend.models import (
    APICostLog, Draft, Node, NodeContextArtifact, TTSChunk, UserTodo,
)
from backend.utils import (
    live_call, live_call_reply, live_call_stream, tts_stream)
from backend.utils.interrupted import interrupted_of
from backend.utils.live_call_reply import CallStopped
from backend.utils.live_call_text import (
    HEARD_LINE, HEARD_LINE_AT_END, SILENCE_LINE, call_note)

PENDING = "[LLM response generation pending...]"
LONG = ("I hear that the week was heavy for you. "
        "You wrote on Monday that the garden helps. "
        "Would an hour there today be possible?")


class _Provider(_LiveProvider):
    """Also keeps what each call was sent."""
    sent = []

    @classmethod
    def get_completion(cls, model_id, messages, api_keys, **kwargs):
        cls.sent.append(dict(
            kwargs, messages=json.loads(json.dumps(messages))))
        return super().get_completion(model_id, messages, api_keys, **kwargs)


@pytest.fixture
def call(voice, live, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _Provider)
    monkeypatch.setattr(live_call_reply, "MODEL_CALL_THREADED", False)
    monkeypatch.setattr(live_call_reply, "STOP_LOOK_SECONDS", 0)
    monkeypatch.setattr(live_call_reply, "TEXT_WRITE_SECONDS", 0)
    import backend.utils.audio_storage as storage
    monkeypatch.setattr(storage, "AUDIO_STORAGE_ROOT", tmp_path)
    # Whatever Voice does: a call is spoken while it is written.
    live.config["STREAMING_VOICE_TTS"] = False
    live.config["LIVE_CALL_EFFORT"] = "low"
    monkeypatch.setitem(live.config["SUPPORTED_MODELS"]["gpt-5"],
                        "lowest_effort", "low")
    _Provider.sent = []
    live.redis = live_call_redis.install(monkeypatch)
    live.audio = tmp_path
    return live


class _ReplyRow:
    """The reply's placeholder; its id is known also once it is gone."""

    def __init__(self, node):
        self.__dict__.update(node=node, id=node.id)

    def __getattr__(self, name):
        return getattr(self.node, name)

    def __setattr__(self, name, value):
        setattr(self.node, name, value)


def _turn(mark="call-1"):
    """A Voice thread with an entry of a call and its reply's
    placeholder: (alice, entry, reply)."""
    alice, system, entry, reply = _build_chain("voice")
    reply.tool_calls_meta = json.dumps([{"name": "_call", "call": mark}])
    _db.session.commit()
    return alice, entry, _ReplyRow(reply)


def _run(entry, reply, alice, silent=False, started=None):
    started = started or entry.created_at.replace(microsecond=0)
    return _llm_task_mod.generate_llm_response(
        _FakeSelf(), entry.id, reply.id, "gpt-5", alice.id,
        source_mode="voice",
        call={"started": started.isoformat(), "silent": silent})


def _files(app):  # noqa: F811
    return sorted(p.name for p in app.audio.rglob("*") if p.is_file())


def _nothing_left(app, reply_id):  # noqa: F811
    """The reply is gone: its rows, its parts, its files."""
    assert _fresh(reply_id) is None
    assert TTSChunk.query.count() == 0
    assert _files(app) == []


def _stop(reply_id, user, heard=0, **more):
    return lambda _listener: live_call.stop_reply(
        reply_id, user.id, heard, **more)


def _texts(sent):
    return [[b.get("text", "") for b in m["content"]]
            for m in sent["messages"]]


def _costs():
    return APICostLog.query.filter_by(request_type="conversation").all()


# ── A whole reply ────────────────────────────────────────────────────────

class TestAReply:
    def test_is_written_spoken_and_marked(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([LONG[:20], LONG[20:]], _resp(LONG))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == LONG
        assert node.llm_task_status == node.tts_task_status == "completed"
        assert node.streaming_content is None and node.heard_chars is None
        meta = json.loads(node.tool_calls_meta)
        assert meta[0] == {"name": "_call", "call": "call-1"}
        assert meta[-1] == {"name": "_mode", "source_mode": "call"}
        parts = _chunks(reply.id)
        # What is said in each part is kept beside its sound.
        assert " ".join(p.spoken_text for p in parts) == LONG
        assert all(p.audio_url for p in parts) and node.audio_tts_url
        # The page's stream was told of the text, the parts and the end.
        assert len(call.redis.woken) >= 4
        assert set(call.redis.woken) == {f"loore:call:wake:{reply.id}"}

    def test_the_first_part_may_be_one_short_sentence(self, call):
        alice, entry, reply = _turn()
        first = "I hear that the week was heavy for you."   # 39
        first = first[:-1] + " now."
        _Provider.reset([([first + " " + "And more words " * 20],
                          _resp("x"))])
        speeds = []
        import backend.utils.tts_stream_text as tst
        assert 40 <= len(first) < tst.MIN_FIRST_CHUNK_CHARS
        planner = tst.ChunkPlanner(live_call_reply.FIRST_PART_CHARS)
        schedule = tst.SpeechSchedule(
            min_first=live_call_reply.FIRST_PART_CHARS)
        planner.add([("text", first + " And more")])
        for now in (0.0, 1.0):
            limit, jit, least, _ = schedule.next_cut(
                now, planner.pending_chars)
            chunk = planner.take(limit, jit, least)
            speeds.append(chunk.text if chunk else None)
            schedule.played(3.0, now)
            if now == 0.0:
                planner.add([("text", " words come here. And")])
        # The next one as in Voice: not before 80 characters.
        assert speeds == [first, None]
        # Voice waits with the first one, too.
        planner = tst.ChunkPlanner()
        planner.add([("text", first + " And more")])
        limit, jit, least, _ = tst.SpeechSchedule().next_cut(
            0.0, planner.pending_chars)
        assert planner.take(limit, jit, least) is None

    def test_reading_tools_only_and_the_calls_effort(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([(["Fine."], _resp("Fine."))])
        _run(entry, reply, alice)
        sent = _Provider.sent[0]
        names = {t["name"] for t in sent["tools"]}
        assert names and names <= _llm_task_mod.RETRIEVAL_TOOLS
        assert "read_artifact" in names
        assert sent["effort"] == "low"

    @pytest.mark.parametrize("setting, model_takes", [("", True),
                                                      ("low", False)])
    def test_no_effort(self, call, setting, model_takes, monkeypatch):
        call.config["LIVE_CALL_EFFORT"] = setting
        if not model_takes:
            monkeypatch.delitem(
                call.config["SUPPORTED_MODELS"]["gpt-5"], "lowest_effort")
        alice, entry, reply = _turn()
        _Provider.reset([(["Fine."], _resp("Fine."))])
        _run(entry, reply, alice)
        assert "effort" not in _Provider.sent[0]

    def test_voice_keeps_its_tools_effort_and_mode(self, call):
        alice, entry, reply = _turn()
        reply.tool_calls_meta = None
        _db.session.commit()
        call.config["STREAMING_VOICE_TTS"] = True
        _Provider.reset([(["Fine."], _resp("Fine."))])
        _llm_task_mod.generate_llm_response(
            _FakeSelf(), entry.id, reply.id, "gpt-5", alice.id,
            source_mode="voice")
        sent = _Provider.sent[0]
        assert "effort" not in sent
        assert "update_artifact" in {t["name"] for t in sent["tools"]}
        text = json.dumps(sent["messages"])
        assert "[Mode: Voice." in text and "Live call" not in text
        assert [c.spoken_text for c in _chunks(reply.id)] == [None]
        assert call.redis.every == []

    def test_a_proposal_in_the_text_is_not_one(self, call):
        alice, entry, reply = _turn()
        text = "Sure.\n\n### New Tasks\n- [ ] water the plants\n"
        _Provider.reset([([text], _resp(text))])
        _run(entry, reply, alice)
        assert Draft.query.count() == 0

    def test_a_tool_that_changes_something_is_not_run(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([(["Noted."], _resp("Noted.", tool_calls=[{
            "id": "t", "name": "update_artifact",
            "input": {"kind": "memory", "content": "x"}}]))])
        _run(entry, reply, alice)
        assert _Provider.calls == 1
        assert _fresh(reply.id).get_content() == "Noted."
        assert "update_artifact" not in _fresh(reply.id).tool_calls_meta

    def test_a_failure(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([RuntimeError("down")], None)])
        with pytest.raises(RuntimeError):
            _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.llm_task_status == "failed"
        assert node.tts_task_status == "failed"
        assert call.redis.woken

    def test_nothing_said_reaches_redis_or_the_log(self, call, caplog):
        alice, entry, reply = _turn()
        entry.set_content("The marigold is a secret.")
        _db.session.commit()
        answer = "The tulips are one as well, and I will keep them."
        _Provider.reset([([answer], _resp(answer))])
        with caplog.at_level("INFO"):
            _run(entry, reply, alice)
        everything = " ".join(map(str, call.redis.every)) + caplog.text
        assert "marigold" not in everything and "tulips" not in everything


# ── What the model reads ─────────────────────────────────────────────────

def _next_turn(alice, reply, text="Go on, please."):
    """The next entry under *reply* and its placeholder."""
    entry = Node(user_id=alice.id, human_owner_id=alice.id,
                 parent_id=reply.id, node_type="user",
                 privacy_level="private", ai_usage="chat")
    entry.set_content(text)
    _db.session.add(entry)
    _db.session.flush()
    llm = Node(user_id=reply.user_id, human_owner_id=alice.id,
               parent_id=entry.id, node_type="llm", llm_model="gpt-5",
               llm_task_status="pending", privacy_level="private",
               ai_usage="chat",
               tool_calls_meta=json.dumps([{"name": "_call",
                                            "call": "call-1"}]))
    llm.set_content(PENDING)
    _db.session.add(llm)
    _db.session.commit()
    return entry, llm


class TestWhatTheModelReads:
    def test_the_note_is_the_same_on_every_turn(self, call):
        alice, entry, reply = _turn()
        started = entry.created_at.replace(microsecond=0)
        _Provider.reset([([LONG], _resp(LONG)), (["Yes."], _resp("Yes."))])
        _run(entry, reply, alice, started=started)
        second, llm = _next_turn(alice, _fresh(reply.id))
        _run(second, llm, alice, started=started)
        first, later = (_texts(s) for s in _Provider.sent)
        # [prompt] [note] [entry] ..., the first turn's messages the
        # beginning of the second's: the cache reads them.
        assert first[1][0].endswith(call_note())
        assert later[:len(first)] == first
        assert sum(call_note() in t for m in later for t in m) == 1

    def test_before_the_calls_first_entry_only(self, call):
        alice, entry, reply = _turn()
        entry.created_at = datetime.utcnow() - timedelta(hours=3)
        reply.set_content("From before the call.")
        reply.llm_task_status = "completed"
        _db.session.commit()
        new, llm = _next_turn(alice, reply)
        _Provider.reset([(["Yes."], _resp("Yes."))])
        _run(new, llm, alice, started=new.created_at.replace(microsecond=0))
        texts = [m[0] for m in _texts(_Provider.sent[0])]
        at = next(i for i, t in enumerate(texts) if call_note() in t)
        assert "From before the call." in texts[at - 1]
        assert "Go on, please." in texts[at + 1]

    def test_the_silence_line_only_after_a_silence(self, call):
        for silent in (False, True):
            _db.drop_all()
            _db.create_all()
            _Provider.sent = []
            alice, entry, reply = _turn()
            _Provider.reset([(["Yes."], _resp("Yes."))])
            _run(entry, reply, alice, silent=silent)
            assert (SILENCE_LINE in _texts(_Provider.sent[0])[-1][0]
                    ) is silent

    def test_voice_after_the_call_gets_its_mode_note(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([LONG], _resp(LONG)), (["Yes."], _resp("Yes."))])
        _run(entry, reply, alice)
        second, llm = _next_turn(alice, _fresh(reply.id))
        llm.tool_calls_meta = None
        _db.session.commit()
        _llm_task_mod.generate_llm_response(
            _FakeSelf(), second.id, llm.id, "gpt-5", alice.id,
            source_mode="voice")
        text = json.dumps(_Provider.sent[1]["messages"])
        assert "[Mode: Voice." in text and "Live call" not in text

    def test_where_they_began_to_speak(self, call):
        alice, entry, reply = _turn()
        reply.set_content(LONG)
        reply.llm_task_status = "completed"
        reply.heard_chars = 45
        _db.session.commit()
        started = entry.created_at.replace(microsecond=0)
        sent = []
        for _ in range(2):
            second, llm = _next_turn(alice, _fresh(reply.id))
            _Provider.reset([(["Yes."], _resp("Yes."))])
            _run(second, llm, alice, started=started)
            sent.append(next(m[0] for m in _texts(_Provider.sent[-1])
                             if "the week was heavy" in m[0]))
        assert sent[0] == sent[1]
        before, after = sent[0].split(f"\n{HEARD_LINE}\n")
        # Between two words, in the middle of a sentence.
        assert before.endswith("I hear that the week was heavy for you. You")
        assert after.startswith("wrote on Monday")
        # Only what the model is sent has it.
        assert _fresh(reply.id).get_content() == LONG

    def test_nobody_elses_model_reads_where_they_spoke(self, call):
        """The reply is public later; another person asks under it."""
        alice, entry, reply = _turn()
        reply.set_content(LONG)
        reply.llm_task_status = "completed"
        reply.heard_chars = 45
        entry.privacy_level = reply.privacy_level = "public"
        bob = _mk_user("bob", approved=True)
        _db.session.commit()
        second, llm = _next_turn(bob, _fresh(reply.id))
        _Provider.reset([(["Yes."], _resp("Yes."))])
        _llm_task_mod.generate_llm_response(
            _FakeSelf(), second.id, llm.id, "gpt-5", bob.id,
            source_mode="voice")
        read = json.dumps(_Provider.sent[-1]["messages"])
        assert "the week was heavy" in read
        assert "began to speak" not in read


# ── Stopping ─────────────────────────────────────────────────────────────

class TestStop:
    def test_before_the_task_starts(self, call):
        alice, entry, reply = _turn()
        assert live_call.stop_reply(reply.id, alice.id, 0) == entry.id
        assert _fresh(reply.id) is not None     # the task's to remove
        _Provider.reset([])
        result = _run(entry, reply, alice)
        assert result["status"] == "cancelled" and _Provider.calls == 0
        _nothing_left(call, reply.id)
        assert _fresh(entry.id).deleted_at is None

    def test_removed_before_the_task_starts(self, call):
        alice, entry, reply = _turn()
        assert live_call.remove_reply(reply.id, alice.id)
        _run(entry, reply, alice)
        _nothing_left(call, reply.id)
        # Its stream says why it is gone.
        assert live_call.outcome_of(reply.id, alice.id) == "removed"

    def test_the_row_is_gone_already(self, call):
        alice, entry, reply = _turn()
        reply_id = reply.id
        _db.session.delete(reply.node)
        _db.session.commit()
        started = entry.created_at.isoformat()
        assert _llm_task_mod.generate_llm_response(
            _FakeSelf(), entry.id, reply_id, "gpt-5", alice.id,
            source_mode="voice", call={"started": started})[
                "status"] == "cancelled"

    def test_while_it_is_written(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([
            "I hear you. The week ", "was heavy.",
            _stop(reply.id, alice, heard=11, ended=True),
            " Never", " reached."],
            _resp("never"))])
        result = _run(entry, reply, alice)
        assert result["reason"] == "stopped"
        node = _fresh(reply.id)
        assert node.get_content() == "I hear you. The week was heavy."
        assert node.llm_task_status == "completed"
        assert node.heard_chars == 11
        assert node.streaming_content is None
        # The task, ending, left the mark that it was Stop.
        assert interrupted_of(node, alice.id) == {
            "said": "I hear you.", "rest": "The week was heavy.",
            "line": "Loore was stopped here. It didn't say the rest:"}
        # No half of a sound: it can be read aloud as any other later.
        assert node.tts_task_status is None and node.audio_tts_url is None
        assert TTSChunk.query.count() == 0 and _files(call) == []
        # What it used is charged: the prompt, and what was written.
        cost, = _costs()
        assert cost.input_tokens > 0 and cost.output_tokens > 0

    def test_removed_while_it_is_written(self, call):
        alice, entry, reply = _turn()

        def go_on(_listener):
            assert live_call.remove_reply(reply.id, alice.id)
        _Provider.reset([(["I hear you. ", go_on, "More."], _resp("x"))])
        _run(entry, reply, alice)
        _nothing_left(call, reply.id)
        assert len(_costs()) == 1

    def test_as_it_has_just_been_written(self, call, monkeypatch):
        """The model is done, the reply not saved yet."""
        alice, entry, reply = _turn()
        real = _llm_task_mod.strip_edge_timestamps

        def stop_now(text):
            live_call.stop_reply(reply.id, alice.id, 5)
            return real(text)
        monkeypatch.setattr(_llm_task_mod, "strip_edge_timestamps", stop_now)
        _Provider.reset([([LONG], _resp(LONG))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == LONG and node.heard_chars == 5
        assert node.llm_task_status == "completed"
        assert node.tts_task_status is None and TTSChunk.query.count() == 0
        # Paid once, by what the provider said.
        assert [(c.input_tokens, c.output_tokens) for c in _costs()] == [
            (5, 5)]

    @pytest.mark.parametrize("removed", [False, True])
    def test_while_it_is_spoken(self, call, removed, monkeypatch):
        """All is written; the first part is made, the second begins."""
        alice, entry, reply = _turn()
        text = " ".join([LONG] * 6)
        real, made = _FakeAudio.synthesize, []

        def synthesize(self, said, path, section_end, mark=None):
            made.append(said)
            if len(made) == 2:
                if removed:
                    live_call.remove_reply(reply.id, alice.id)
                else:
                    live_call.stop_reply(reply.id, alice.id, 10)
            return real(self, said, path, section_end, mark=mark)
        monkeypatch.setattr(_FakeAudio, "synthesize", synthesize)
        _Provider.reset([([text], _resp(text))])
        _run(entry, reply, alice)
        assert len(made) == 2
        if removed:
            _nothing_left(call, reply.id)
            return
        node = _fresh(reply.id)
        assert node.get_content() == text and node.heard_chars == 10
        assert node.tts_task_status is None
        assert TTSChunk.query.count() == 0 and _files(call) == []

    def test_after_everything(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([LONG], _resp(LONG))])
        _run(entry, reply, alice)
        assert live_call.stop_reply(reply.id, alice.id, 45) == reply.id
        node = _fresh(reply.id)
        # The sound is whole and stays; the place is kept.
        assert node.tts_task_status == "completed" and node.audio_tts_url
        assert node.heard_chars == 45

    def test_a_failure_after_the_stop_is_none(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([(["I hear you. ", _stop(reply.id, alice, 3),
                           RuntimeError("closed")], None)])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.llm_task_status == "completed"
        assert node.llm_task_error is None
        assert node.get_content() == "I hear you."

    def test_deleted_by_the_person_waits_in_the_bin(self, call):
        alice, entry, reply = _turn()

        def delete(_listener):
            node = _db.session.get(Node, reply.id)
            node.deleted_at = datetime.utcnow()
            _db.session.commit()
        _Provider.reset([(["I hear you.", delete], _resp("I hear you."))])
        _run(entry, reply, alice)
        assert _fresh(reply.id).deleted_at is not None


def _todo(alice):
    todo = UserTodo(user_id=alice.id, generated_by="t")
    todo.set_content("- [ ] call the plumber")
    _db.session.add(todo)
    _db.session.flush()
    system = Node.query.order_by(Node.id).first()
    _db.session.add(NodeContextArtifact(
        node_id=system.id, artifact_type="todo", artifact_id=todo.id))
    _db.session.commit()


LOOK = _resp("Let me look.", tool_calls=[{
    "id": "t1", "name": "read_artifact", "input": {"kind": "todo"}}])


class TestLookingSomethingUp:
    def test_both_steps_are_the_reply(self, call):
        alice, entry, reply = _turn()
        _todo(alice)
        _Provider.reset([
            (["Let me look.", _Tool("read_artifact")], LOOK),
            (["The plumber."], _resp("The plumber."))])
        _run(entry, reply, alice)
        nodes = live_call.reply_nodes(reply.id, alice.id)
        assert [n.get_content() for n in nodes] == [
            "Let me look.", "The plumber."]
        assert live_call.call_of_reply(nodes[0]) == "call-1"
        assert all(n.tts_task_status == "completed" for n in nodes)
        assert [s["effort"] for s in _Provider.sent] == ["low", "low"]
        assert _Provider.sent[0]["tools"] == _Provider.sent[1]["tools"]

    def test_nothing_more_to_say_after_the_look(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([
            (["Let me look.", _Tool("read_artifact")], LOOK),
            (["[listen", "ing]"], _resp("[listening]"))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.continuation_node_id is None
        assert node.get_content() == "Let me look."
        assert node.tts_task_status == "completed"
        assert Node.query.filter_by(parent_id=reply.id).count() == 0
        assert live_call.outcome_of(reply.id, alice.id) is None

    @pytest.mark.parametrize("written", ["", "The plumber "])
    def test_stopped_in_the_second_step(self, call, written):
        alice, entry, reply = _turn()
        _Provider.reset([
            (["Let me look.", _Tool("read_artifact")], LOOK),
            ([written, _stop(reply.id, alice, 12), "comes."],
             _resp("x"))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.llm_task_status == "completed"
        below = Node.query.filter_by(parent_id=reply.id).all()
        if not written:
            assert below == [] and node.continuation_node_id is None
        else:
            assert [n.get_content() for n in below] == ["The plumber"]
            assert below[0].llm_task_status == "completed"
            assert below[0].heard_chars == 0
        assert {c.node_id for c in TTSChunk.query} <= {reply.id}

    def test_stopped_while_it_looks(self, call, monkeypatch):
        alice, entry, reply = _turn()
        real = _llm_task_mod._execute_tool_calls

        def look(*args, **kwargs):
            live_call.stop_reply(reply.id, alice.id, 4)
            return real(*args, **kwargs)
        monkeypatch.setattr(_llm_task_mod, "_execute_tool_calls", look)
        _Provider.reset([
            (["Let me look.", _Tool("read_artifact")], LOOK)])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == "Let me look."
        assert node.continuation_node_id is None and node.heard_chars == 4
        assert Node.query.filter_by(parent_id=reply.id).count() == 0

    @pytest.mark.parametrize("steps", [1, 2])
    def test_the_next_words_came_before_the_stop(self, call, steps):
        """The page's stop failed and is sent again after the next turn:
        no step stays unfinished, and the words stand where they would
        have stood, not under a reply that never had a word."""
        alice, entry, reply = _turn()
        last = reply
        if steps == 2:
            last = _next_turn(alice, reply)[1]
            last.parent_id = reply.id
            reply.set_content("Let me look.")
            reply.llm_task_status = "completed"
            reply.continuation_node_id = last.id
        last.llm_task_status = "processing"
        _db.session.commit()
        words, _ = _next_turn(alice, _fresh(last.id), "And another thing.")
        words_id, last_id, at = words.id, last.id, words.updated_at
        tip = live_call.stop_reply(reply.id, alice.id, 4)
        assert Node.query.filter(
            Node.id.in_([reply.id, last_id]),
            Node.llm_task_status == "processing").count() == 0
        assert tip == _fresh(words_id).parent_id == (
            reply.id if steps == 2 else entry.id)
        assert _fresh(words_id).updated_at == at
        if steps == 2:
            assert _fresh(reply.id).continuation_node_id is None
            assert _fresh(reply.id).heard_chars == 4
        # The task that answers those words may have read this row: it is
        # marked, and goes with the daily clean-up, not under that task.
        assert _fresh(last_id).deleted_at is not None
        assert live_call.outcome_of(last_id, alice.id) is None

    def test_another_persons_words_stay_where_they_are(self, call):
        alice, entry, reply = _turn()
        bob = _mk_user("bob", approved=True)
        _db.session.commit()
        theirs, _ = _next_turn(bob, _fresh(reply.id), "Mine.")
        assert live_call.stop_reply(reply.id, alice.id, 0) == entry.id
        assert _fresh(theirs.id).parent_id == reply.id
        node = _fresh(reply.id)
        assert node.llm_task_status == "cancelled" and not node.deleted_at

    def test_the_second_step_fails(self, call):
        """The first was spoken: the next words go under it, and the model
        never reads the unwritten step's text as its own."""
        alice, entry, reply = _turn()
        _Provider.reset([
            (["Let me look.", _Tool("read_artifact")], LOOK),
            ([RuntimeError("closed")], None)])
        with pytest.raises(RuntimeError):
            _run(entry, reply, alice)
        failed = _fresh(_fresh(reply.id).continuation_node_id)
        assert failed.llm_task_status == "failed"
        assert failed.get_content() == PENDING == live_call.PENDING_REPLY
        name, data, _ = live_call_stream.ReplyView(
            reply.id, alice.id).look()[-1]
        assert (name, data["parent_id"]) == ("failed", reply.id)
        # Whichever step the page names.
        for named in (reply.id, failed.id):
            place, known = live_call.alive_place(named, alice.id)
            assert (place.id, known) == (reply.id, True)
        assert live_call.stop_reply(reply.id, alice.id, 4) == reply.id
        second, llm = _next_turn(alice, _fresh(reply.id))
        _Provider.reset([(["Yes."], _resp("Yes."))])
        _run(second, llm, alice, started=entry.created_at)
        read = json.dumps(_Provider.sent[-1]["messages"])
        assert json.dumps(f"Let\n{HEARD_LINE}\nme look.")[1:-1] in read
        assert "pending" not in read

    def test_nothing_of_it_was_ever_written(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([RuntimeError("closed")], None)])
        with pytest.raises(RuntimeError):
            _run(entry, reply, alice)
        assert _fresh(reply.id).llm_task_status == "failed"
        assert live_call.alive_place(reply.id, alice.id)[0].id == entry.id
        # A reply that has words goes on being the place, whatever it is.
        node = _fresh(reply.id)
        node.set_content("Half an answer.")
        _db.session.commit()
        assert live_call.alive_place(reply.id, alice.id)[0].id == reply.id


class TestPaid:
    """A model call that ended by itself has one cost row, whatever
    becomes of the reply before that row is written."""

    @pytest.mark.parametrize("change", ["stop", "remove"])
    @pytest.mark.parametrize("last", [True, False])
    def test_stopped_as_the_model_ends(self, call, monkeypatch, change,
                                       last):
        from backend.utils.llm_stream import ReplyStream
        alice, entry, reply = _turn()
        real = ReplyStream.finish

        def finish(stream):
            if last:
                real(stream)
            if change == "stop":
                live_call.stop_reply(reply.id, alice.id, 0)
            else:
                live_call.remove_reply(reply.id, alice.id)
                _db.session.commit()
            if not last:
                real(stream)
        monkeypatch.setattr(ReplyStream, "finish", finish)
        _Provider.reset([([LONG[:20], LONG[20:]], _resp(LONG))])
        _run(entry, reply, alice)
        assert len(_costs()) == 1

    def test_nothing_but_thoughts(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([], dict(_resp(""), truncated=True))])
        with pytest.raises(Exception):
            _run(entry, reply, alice)
        assert _fresh(reply.id).llm_task_status == "failed"
        assert len(_costs()) == 1

    def test_a_usual_reply_pays_once(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([
            (["Let me look.", _Tool("read_artifact")], LOOK),
            (["The plumber."], _resp("The plumber."))])
        _run(entry, reply, alice)
        assert len(_costs()) == 2


# ── [listening] ──────────────────────────────────────────────────────────

class TestListening:
    @pytest.mark.parametrize("pieces", [
        ["[listening]"], ["[", "list", "ening", "]"], ["\n [Listening]"],
        ["[2026-12-22 10:00 CET] ", "[listening]"],
        ["[listening] I am here."]])
    def test_no_word_no_sound_no_node(self, call, pieces):
        alice, entry, reply = _turn()
        seen = []

        def look(_listener):
            seen.append(_fresh(reply.id).streaming_content)
        script = [p for piece in pieces for p in (piece, look)]
        _Provider.reset([(script, _resp("[listening]"))])
        result = _run(entry, reply, alice)
        assert result["reason"] == "listening"
        assert not any(seen) and _FakeAudio.spoken == []
        _nothing_left(call, reply.id)
        assert live_call.outcome_of(reply.id, alice.id) == "listening"
        assert _fresh(entry.id).get_content() == "what's on my reading list?"
        assert len(_costs()) == 1

    def test_until_they_press_stop(self, call):
        from backend.utils.live_call_stream import ReplyView
        alice, entry, reply = _turn()
        text = "[silent until stop] I will just listen."
        _Provider.reset([([text[:9], text[9:]], _resp(text))])
        assert _run(entry, reply, alice)["reason"] == "until_stop"
        _nothing_left(call, reply.id)
        assert _FakeAudio.spoken == []
        assert ReplyView(reply.id, alice.id).look() == [
            ("listening", {"until_stop": True}, None)]

    def test_a_promised_change(self, call):
        """The mark is neither heard nor kept; the page is told of it."""
        from backend.utils.live_call_stream import ReplyView
        alice, entry, reply = _turn()
        said = "I'll prepare that for you when you press Stop."
        _Provider.reset([(["[at ", "stop] ", said],
                          _resp("[at stop] " + said))])
        _run(entry, reply, alice)
        assert _fresh(reply.id).get_content() == said
        assert [t for t, _ in _FakeAudio.spoken] == [said]
        events = {name: data for name, data, _ in ReplyView(
            reply.id, alice.id).look()}
        assert events["text"] == {"text": said, "at_stop": True}
        assert events["done"]["at_stop"] is True
        # The reply to Stop is asked for it, also when nothing new was said.
        from backend.utils.live_call_text import PROMISED_LINE
        change = Node(user_id=reply.user_id, human_owner_id=alice.id,
                      parent_id=reply.id, node_type="llm",
                      llm_model="gpt-5", llm_task_status="pending",
                      privacy_level="private", ai_usage="chat")
        change.set_content(PENDING)
        _db.session.add(change)
        _db.session.commit()
        _Provider.reset([(["Here it is."], _resp("Here it is."))])
        _llm_task_mod.generate_llm_response(
            _FakeSelf(), reply.id, change.id, "gpt-5", alice.id,
            source_mode="voice", promised=True)
        assert PROMISED_LINE in json.dumps(
            _Provider.sent[-1]["messages"], ensure_ascii=False)
        assert _Provider.sent[-1]["messages"][-1]["role"] == "user"

    def test_the_first_reflection_has_no_tools_live_either(
            self, call, monkeypatch):
        """Neither the answers nor the one to Stop: nothing is looked up,
        and nothing is promised, even when the model writes the mark."""
        from backend.models import UserPrompt
        from backend.utils import free_period
        from backend.utils.live_call_stream import ReplyView
        from backend.utils.live_call_text import PROMISED_LINE
        monkeypatch.setattr(
            free_period, "reflection_caps", lambda *a: types.SimpleNamespace(
                output=4321, reply=2000))
        alice, entry, reply = _turn()
        root = _db.session.get(Node, entry.parent_id)
        for row in (root, UserPrompt.query.get(
                root.get_artifact("prompt").id)):
            row.prompt_key = "cohort_first_reflection"
        _db.session.commit()
        said = "That sounds like a full week."
        _Provider.reset([(["[at stop] ", said], _resp("[at stop] " + said))])
        _run(entry, reply, alice)
        sent = _Provider.sent[-1]
        text = json.dumps(sent["messages"], ensure_ascii=False)
        assert not sent.get("tools")
        assert "[Mode: Live conversation." in text
        for gone in ("look things up", "[at stop]", "prepare"):
            assert gone not in text, gone
        assert _fresh(reply.id).get_content() == said
        assert not live_call.is_promised(reply.id)
        assert not any("at_stop" in data for _, data, _ in ReplyView(
            reply.id, alice.id).look())

        # Stop: today's reply in that thread, whatever the page asked for.
        final = Node(user_id=reply.user_id, human_owner_id=alice.id,
                     parent_id=reply.id, node_type="llm", llm_model="gpt-5",
                     llm_task_status="pending", privacy_level="private",
                     ai_usage="chat")
        final.set_content(PENDING)
        _db.session.add(final)
        _db.session.commit()
        _Provider.reset([(["Rest well."], _resp("Rest well."))])
        _llm_task_mod.generate_llm_response(
            _FakeSelf(), reply.id, final.id, "gpt-5", alice.id,
            source_mode="voice", promised=True)
        sent = _Provider.sent[-1]
        text = json.dumps(sent["messages"], ensure_ascii=False)
        assert not sent.get("tools") and PROMISED_LINE not in text
        assert _llm_task_mod.TOOLLESS_MODE_NOTES["voice"] in text
        assert sent["max_tokens"] == 4321

    def test_an_answer_without_a_word_is_one_too(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([([], _resp("  "))])
        assert _run(entry, reply, alice)["reason"] == "listening"
        _nothing_left(call, reply.id)
        assert [(c.input_tokens, c.output_tokens) for c in _costs()] == [
            (5, 5)]

    def test_later_in_an_answer_it_is_only_left_out(self, call):
        alice, entry, reply = _turn()
        text = "I am here, take your time with it now. [listening]"
        _Provider.reset([([text[:42], text[42:]], _resp(text))])
        _run(entry, reply, alice)
        clean = "I am here, take your time with it now."
        assert _fresh(reply.id).get_content() == clean
        assert [t for t, _ in _FakeAudio.spoken] == [clean]

    def test_a_bracket_is_no_marker(self, call):
        alice, entry, reply = _turn()
        text = "[listen to this] It is fine."
        _Provider.reset([([text[:7], text[7:]], _resp(text))])
        _run(entry, reply, alice)
        assert _fresh(reply.id).get_content() == text

    def test_stopped_at_the_same_moment(self, call):
        alice, entry, reply = _turn()
        _Provider.reset([(["[listen", _stop(reply.id, alice), "ing]"],
                          _resp("[listening]"))])
        _run(entry, reply, alice)
        _nothing_left(call, reply.id)


# ── The model call in its own thread ─────────────────────────────────────

def _event(kind, **more):
    return types.SimpleNamespace(type=kind, **more)


START = _event("message_start", message=types.SimpleNamespace(
    usage=types.SimpleNamespace(
        input_tokens=10, cache_read_input_tokens=900,
        cache_creation_input_tokens=0, output_tokens=1)))


class _Reply:
    """A ReplyStream that only remembers."""

    def __init__(self):
        self.got = []

    def on_text(self, text):
        self.got.append(text)
        if text == "[listening]":
            raise CallStopped("listening")

    def on_tool_call(self, name):
        self.got.append(f"tool:{name}")

    def on_restart(self):
        self.got.append("restart")
        return False

    def finish(self):
        self.got.append("end")


class TestTheThread:
    @pytest.fixture
    def reply(self, monkeypatch):
        monkeypatch.setattr(live_call_reply, "MODEL_CALL_THREADED", True)
        reply = live_call_reply.CallReply.__new__(live_call_reply.CallReply)
        reply.reply_id, reply.user_id, reply.model_id = 1, 2, "m"
        reply._app = Flask("threads")
        reply._stopped, reply._looked, reply._calls = False, 0.0, []
        reply.unpaid = None
        reply.prompt_chars = 4000
        reply.charged = []

        def charge(response, usage):
            reply.charged.append(response or usage.response(4000, 2, "m"))
        reply._charge = charge
        self.stop = False
        monkeypatch.setattr(live_call_reply, "stop_requested",
                            lambda reply_id: self.stop)
        monkeypatch.setattr(
            live_call_reply, "db", types.SimpleNamespace(
                session=types.SimpleNamespace(
                    rollback=lambda: None, remove=lambda: None)))
        return reply

    def test_passes_everything_on_in_order(self, reply):
        def call(listener):
            listener.on_event(START)
            listener.on_text("One ")
            listener.on_tool_call("read_artifact")
            assert listener.on_restart() is False
            return {"content": "One "}
        told = _Reply()
        assert reply.model_call(call, told) == {"content": "One "}
        assert told.got == ["One ", "tool:read_artifact", "restart", "end"]
        assert reply.charged == []       # the task's usual row pays

    def test_an_error_is_the_tasks(self, reply):
        def call(listener):
            raise ValueError("prompt too long")
        with pytest.raises(ValueError):
            reply.model_call(call, _Reply())
        assert reply.charged == []

    def test_a_stop_does_not_wait_for_the_provider(self, reply):
        ended = threading.Event()

        def call(listener):
            listener.on_event(START)
            listener.on_text("One ")
            try:
                time.sleep(0.6)          # the model thinks
                listener.on_event(_event("content_block_delta"))
                ended.wait(5)
            except BaseException:
                ended.set()
                raise
        threading.Timer(0.1, lambda: setattr(self, "stop", True)).start()
        began = time.monotonic()
        with pytest.raises(CallStopped):
            reply.model_call(call, _Reply())
        assert time.monotonic() - began < 0.3
        # The call itself ends at the provider's next event, and is paid.
        assert ended.wait(2)
        reply._calls[0].thread.join(2)
        charge, = reply.charged
        assert charge["cache_read_input_tokens"] == 900
        assert charge["output_tokens"] >= 0.5 * 80

    def test_listening_lets_the_call_say_what_it_used(self, reply):
        def call(listener):
            listener.on_event(START)
            listener.on_text("[listening]")
            time.sleep(0.1)
            listener.on_event(_event("message_delta",
                                     usage=types.SimpleNamespace(
                                         output_tokens=7)))
            return {"content": "[listening]", "output_tokens": 7}
        with pytest.raises(CallStopped) as stop:
            reply.model_call(call, _Reply())
        assert stop.value.reason == "listening"
        reply._calls[0].thread.join(2)
        assert [c["output_tokens"] for c in reply.charged] == [7]

    def test_done_as_it_is_stopped_is_paid_once(self, reply):
        """The result is there, but the task has left without it."""
        def call(listener):
            listener.on_event(START)
            return {"output_tokens": 3}
        running = live_call_reply._ModelCall(reply._app, call, reply._charge)
        running.thread.start()
        running.thread.join(2)
        running.leave()
        running.leave()
        assert reply.charged == [{"output_tokens": 3}]


# ── The speech thread ────────────────────────────────────────────────────

class TestSpeech:
    def test_a_part_is_given_up_at_the_next_block(self, monkeypatch,
                                                  tmp_path):
        from backend.tasks import tts
        stop = []

        class _Answer:
            headers = {}

            def iter_bytes(self):
                for n in range(100):
                    if n == 3:
                        stop.append(1)
                    yield b"x" * tts.TTS_MP3_BYTES_PER_SEC

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False
        client = types.SimpleNamespace()
        client.with_options = lambda **k: types.SimpleNamespace(
            audio=types.SimpleNamespace(speech=types.SimpleNamespace(
                with_streaming_response=types.SimpleNamespace(
                    create=lambda **kw: _Answer()))))
        engine = tts.SpeechAPIEngine.__new__(tts.SpeechAPIEngine)
        engine._client, engine._user_id = client, 5
        engine._request_type = "tts"
        paid = []
        monkeypatch.setattr(tts, "log_tts_cost",
                            lambda user, secs, kind: paid.append(secs))
        engine.stop = lambda: bool(stop)
        path = tmp_path / "tts_chunk_0.mp3"
        with pytest.raises(tts.SpeechStopped):
            engine.synthesize("Some words.", path)
        assert paid == [4.0] and not path.exists()

    def test_a_sentence_in_two_parts(self, call, tmp_path):
        """The first part ends with a clause: the silence at that seam is
        left out of both files, before they are encrypted."""
        from backend.utils.tts_stream_text import Chunk
        asked = []

        class _Part:
            data = b"whole"

            def without_silence(self, start, end):
                asked.append((start, end))
                part = _Part()
                part.data = b"shorter"
                return part

        class _Audio:
            def synthesize(self, text, path, section_end, mark=None):
                path.write_bytes(b"whole")
                return _Part()

            def duration(self, part):
                return len(part.data)
        alice, entry, reply = _turn()
        reply.tts_task_status = "processing"
        _db.session.commit()
        turn = tts_stream.VoiceTTSStream(
            call, alice.id, tmp_path, audio=_Audio(), threaded=False,
            call=types.SimpleNamespace(
                first_part_chars=40, dek=None, wake=lambda: None,
                is_stopped=lambda: False))
        speech = turn.open_node(reply.node)
        chunks = [Chunk(text, None, 0, False)
                  for text in ("One thing,", "and another.", "Then a third.")]
        chunks[0].clause_end = True
        for index, chunk in enumerate(chunks):
            turn._speak(speech, index, chunk)
        assert asked == [(False, True), (True, False)]
        assert [c.duration for c in _chunks(reply.id)] == [7, 7, 5]
        folder = tmp_path / speech.dir_rel
        assert [(folder / f"tts_chunk_{n}.mp3").read_bytes()
                for n in range(3)] == [b"shorter", b"shorter", b"whole"]

    @pytest.mark.parametrize("engine, after", [
        (None, 60), ("speech", 60), ("azure", 60), ("realtime", None)])
    def test_clauses_only_with_the_engines_that_were_measured(
            self, call, engine, after, monkeypatch):
        monkeypatch.setitem(call.config, "TTS_ENGINE", engine)
        alice, entry, reply = _turn()
        assert live_call_reply.first_clause_after(call) == after
        turn = tts_stream.VoiceTTSStream(
            call, alice.id, call.audio, audio=object(), threaded=False,
            call=types.SimpleNamespace(first_part_chars=40,
                                       first_clause_after=after))
        assert turn.new_planner()._clause_after == after
        in_voice = tts_stream.VoiceTTSStream(
            call, alice.id, call.audio, audio=object(), threaded=False)
        assert in_voice.new_planner()._clause_after is None

    def test_the_end_does_not_wait_for_a_silent_engine(self, monkeypatch,
                                                       tmp_path):
        """The engine has not answered yet when they begin to speak."""
        call = types.SimpleNamespace(
            stopped=False, first_part_chars=40, dek=None, wake=lambda: None)
        call.is_stopped = lambda: call.stopped
        turn = tts_stream.VoiceTTSStream(
            Flask("speech"), 1, tmp_path, audio=object(), threaded=False,
            call=call)
        blocked = threading.Event()
        turn._thread = threading.Thread(target=blocked.wait, daemon=True)
        turn._thread.start()
        threading.Timer(0.15, lambda: setattr(call, "stopped", True)).start()
        began = time.monotonic()
        turn.finish()
        assert time.monotonic() - began < 0.7
        blocked.set()


# ── Never shown, never exported ──────────────────────────────────────────

def test_the_heard_line_is_in_no_export(call):
    from backend.routes import export_data
    alice, entry, reply = _turn()
    reply.set_content(LONG)
    reply.llm_task_status = "completed"
    reply.heard_chars = 45
    _db.session.commit()
    text = export_data.build_user_export_content(
        alice, max_tokens=None, filter_ai_usage=False)
    assert "the week was heavy" in text
    assert "began to speak" not in text
    assert HEARD_LINE_AT_END not in text
